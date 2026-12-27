# Problem Statement 2 — Linux System Operations Scripts

Self-contained Python 3 (standard library only, zero external `pip` dependencies) scripts stored separately under `task2-system-ops/` so they do not conflict with Task 1 (Wisecow Docker/Kubernetes/TLS).

## Contents

| File | Purpose |
| --- | --- |
| `system_health_monitor.py` | Checks Linux CPU, memory, disk space, and running processes against thresholds; logs alerts to console and log file (plus optional JSON snapshot). |
| `automated_backup.py` | Archives a directory to `.tar.gz` with SHA-256 checksum, transfers to local staging, remote SSH (`rsync`/`scp`), or AWS S3 (`aws s3 cp`), prunes expired local backups, and writes a JSON + console report. |
| `.env.example` | Sample environment variable configuration for both scripts. |
| `tests/test_task2.py` | Unit and integration tests executed automatically via GitHub Actions. |

---

## 1. System Health Monitoring Script (`system_health_monitor.py`)

Monitors:
- **CPU Usage** (two-sample diff from `/proc/stat`)
- **Memory Usage** (`MemTotal` / `MemAvailable` from `/proc/meminfo`)
- **Disk Space** (`shutil.disk_usage()` across one or more mount paths)
- **Running Processes** (total count + optional required process checks from `/proc/<pid>`)

Alerts are written to both **stdout** and `--log-file`. Exit code is `0` when healthy and `1` when any alert triggers.

### Usage

```bash
# Single check with default 80% thresholds
python3 task2-system-ops/system_health_monitor.py

# Custom thresholds, multiple mounts, required processes, JSON output
python3 task2-system-ops/system_health_monitor.py \
  --cpu-threshold 80 \
  --mem-threshold 80 \
  --disk-threshold 85 \
  --disk-paths / /var \
  --max-processes 400 \
  --required-processes sshd,cron \
  --log-file logs/system_health.log \
  --json-report logs/system_health.json

# Continuous monitoring every 60 seconds
python3 task2-system-ops/system_health_monitor.py --interval 60
```

### Cron Example (every 5 minutes)

```cron
*/5 * * * * /usr/bin/python3 /path/to/wisecow/task2-system-ops/system_health_monitor.py --log-file /var/log/system_health.log
```

---

## 2. Automated Backup Solution (`automated_backup.py`)

Creates a timestamped `.tar.gz` archive with SHA-256 checksum and sends it to:
- **`local`** — local/NFS backup directory (also writes `.sha256` sidecar and applies `--retention-days` cleanup)
- **`ssh`** — remote Linux server via `scp` or `rsync` over SSH
- **`s3`** — AWS S3 bucket via `aws s3 cp`

Always prints a full **BACKUP REPORT** (status, source, destination, file count, size, SHA-256, duration, errors) and writes it to `--report-file` (JSON). Returns `0` on success and `1` on failure.

### Usage

```bash
# Local directory backup (with 7-day retention)
python3 task2-system-ops/automated_backup.py \
  --source /path/to/important_dir \
  --mode local \
  --dest-dir /var/backups \
  --retention-days 7

# Remote server backup using rsync over SSH
python3 task2-system-ops/automated_backup.py \
  --source /path/to/important_dir \
  --mode ssh \
  --remote-host backup.example.com \
  --remote-user backupuser \
  --remote-path /var/backups/app \
  --ssh-key ~/.ssh/id_rsa \
  --use-rsync

# AWS S3 backup (requires AWS CLI configured)
python3 task2-system-ops/automated_backup.py \
  --source /path/to/important_dir \
  --mode s3 \
  --s3-uri s3://my-backup-bucket/app/

# Safe dry-run (creates archive & verifies checksum without transferring)
python3 task2-system-ops/automated_backup.py \
  --source /path/to/important_dir \
  --mode ssh \
  --remote-host backup.example.com \
  --remote-path /var/backups/app \
  --dry-run
```

### Cron Example (daily at 02:00 AM)

```cron
0 2 * * * /usr/bin/python3 /path/to/wisecow/task2-system-ops/automated_backup.py --source /data --mode local --dest-dir /var/backups --report-file /var/log/backup_report.json
```

---

## Running Tests

```bash
python3 -m unittest discover -s task2-system-ops/tests -v
```
