"""Unit and integration tests for Problem Statement 2 scripts."""

from __future__ import annotations

import json
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

TASK2_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TASK2_DIR))

import automated_backup as backup  # noqa: E402
import system_health_monitor as monitor  # noqa: E402


class TestSystemHealthMonitor(unittest.TestCase):
    def test_parse_cpu_stat(self) -> None:
        sample = "cpu  1000 200 300 4000 500 0 0 0 0 0\ncpu0 500 100 150 2000 250 0 0 0 0 0\n"
        idle, total = monitor.parse_cpu_stat(sample)
        self.assertEqual(idle, 4500)
        self.assertEqual(total, 6000)

    def test_parse_meminfo(self) -> None:
        sample = "MemTotal:       8000000 kB\nMemAvailable:   2000000 kB\n"
        info = monitor.parse_meminfo(sample)
        self.assertEqual(info["MemTotal"], 8000000)
        self.assertEqual(info["MemAvailable"], 2000000)

    def test_get_memory_usage_from_tempfile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            meminfo = Path(tmp) / "meminfo"
            meminfo.write_text("MemTotal: 1000000 kB\nMemAvailable: 200000 kB\n", encoding="utf-8")
            stats = monitor.get_memory_usage(meminfo)
            self.assertAlmostEqual(stats["percent"], 80.0, places=2)

    def test_evaluate_health_alerts(self) -> None:
        alerts = monitor.evaluate_health(
            cpu_percent=91.5,
            memory={"percent": 88.0, "used_mb": 7040.0, "total_mb": 8000.0, "available_mb": 960.0},
            disks={"/": {"percent": 85.0, "used_gb": 85.0, "total_gb": 100.0, "free_gb": 15.0}},
            processes=[{"pid": "1", "name": "systemd", "cmdline": "/sbin/init"}],
            cpu_threshold=80.0,
            mem_threshold=80.0,
            disk_threshold=80.0,
            max_processes=0,
            required_processes=["sshd"],
        )
        self.assertEqual(len(alerts), 4)
        self.assertTrue(any("HIGH CPU USAGE" in a for a in alerts))
        self.assertTrue(any("HIGH MEMORY USAGE" in a for a in alerts))
        self.assertTrue(any("HIGH DISK USAGE" in a for a in alerts))
        self.assertTrue(any("MISSING REQUIRED PROCESS" in a for a in alerts))

    def test_evaluate_health_healthy(self) -> None:
        alerts = monitor.evaluate_health(
            cpu_percent=22.0,
            memory={"percent": 40.0, "used_mb": 3200.0, "total_mb": 8000.0, "available_mb": 4800.0},
            disks={"/": {"percent": 35.0, "used_gb": 35.0, "total_gb": 100.0, "free_gb": 65.0}},
            processes=[{"pid": "10", "name": "sshd", "cmdline": "/usr/sbin/sshd -D"}],
            cpu_threshold=80.0,
            mem_threshold=80.0,
            disk_threshold=80.0,
            max_processes=500,
            required_processes=["sshd"],
        )
        self.assertEqual(alerts, [])


class TestAutomatedBackup(unittest.TestCase):
    def test_local_backup_success_and_report(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "sample_data"
            dest = root / "backups"
            log_file = root / "backup.log"
            report_file = root / "backup_report.json"

            src.mkdir()
            (src / "hello.txt").write_text("wisecow backup test", encoding="utf-8")
            nested = src / "sub"
            nested.mkdir()
            (nested / "config.ini").write_text("enabled=true\n", encoding="utf-8")

            rc = backup.main(
                [
                    "--source",
                    str(src),
                    "--mode",
                    "local",
                    "--dest-dir",
                    str(dest),
                    "--log-file",
                    str(log_file),
                    "--report-file",
                    str(report_file),
                ]
            )
            self.assertEqual(rc, 0)
            self.assertTrue(report_file.exists())
            self.assertTrue(log_file.exists())

            report = json.loads(report_file.read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "SUCCESS")
            self.assertEqual(report["file_count"], 2)
            self.assertEqual(len(report["sha256"]), 64)

            archive = Path(report["destination"])
            self.assertTrue(archive.exists())
            self.assertTrue(archive.with_suffix(archive.suffix + ".sha256").exists())
            with tarfile.open(archive, "r:gz") as tar:
                names = tar.getnames()
            self.assertEqual(len(names), 2)

    def test_missing_source_reports_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report_file = root / "fail_report.json"
            rc = backup.main(
                [
                    "--source",
                    str(root / "does_not_exist"),
                    "--mode",
                    "local",
                    "--dest-dir",
                    str(root / "backups"),
                    "--log-file",
                    str(root / "backup.log"),
                    "--report-file",
                    str(report_file),
                ]
            )
            self.assertEqual(rc, 1)
            report = json.loads(report_file.read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "FAILED")
            self.assertIn("does not exist", report["error"])

    def test_ssh_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "data"
            src.mkdir()
            (src / "a.txt").write_text("abc", encoding="utf-8")
            report_file = root / "ssh_report.json"
            rc = backup.main(
                [
                    "--source",
                    str(src),
                    "--mode",
                    "ssh",
                    "--remote-host",
                    "backup.example.com",
                    "--remote-user",
                    "ops",
                    "--remote-path",
                    "/var/backups",
                    "--use-rsync",
                    "--dry-run",
                    "--log-file",
                    str(root / "backup.log"),
                    "--report-file",
                    str(report_file),
                ]
            )
            self.assertEqual(rc, 0)
            report = json.loads(report_file.read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "SUCCESS")
            self.assertTrue(report["destination"].startswith("DRY-RUN: rsync"))

    def test_s3_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "data"
            src.mkdir()
            (src / "a.txt").write_text("abc", encoding="utf-8")
            report_file = root / "s3_report.json"
            rc = backup.main(
                [
                    "--source",
                    str(src),
                    "--mode",
                    "s3",
                    "--s3-uri",
                    "s3://example-bucket/backups",
                    "--dry-run",
                    "--log-file",
                    str(root / "backup.log"),
                    "--report-file",
                    str(report_file),
                ]
            )
            self.assertEqual(rc, 0)
            report = json.loads(report_file.read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "SUCCESS")
            self.assertTrue(report["destination"].startswith("DRY-RUN: aws s3 cp"))


if __name__ == "__main__":
    unittest.main()
