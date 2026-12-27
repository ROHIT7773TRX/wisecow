#!/usr/bin/env python3
"""Linux System Health Monitoring Script (stdlib-only Python 3).

Monitors CPU usage, memory usage, disk space, and running processes against
configurable thresholds. Alerts are emitted to both stdout/stderr and a log
file when any threshold is exceeded or a required process is missing.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import platform
import shutil
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple


def close_logger_handlers(logger: logging.Logger) -> None:
    for handler in list(logger.handlers):
        handler.flush()
        handler.close()
        logger.removeHandler(handler)


def configure_logger(log_file: Optional[Path]) -> logging.Logger:
    logger = logging.getLogger("system_health_monitor")
    logger.setLevel(logging.INFO)
    close_logger_handlers(logger)

    formatter = logging.Formatter(
        fmt="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S%z",
    )

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)

    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(log_file, encoding="utf-8")
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)

    return logger


def parse_cpu_stat(content: str) -> Tuple[int, int]:
    """Return (idle_time, total_time) parsed from the first line of /proc/stat."""
    for line in content.splitlines():
        if line.startswith("cpu "):
            parts = line.split()[1:]
            values = [int(v) for v in parts]
            idle = values[3] + (values[4] if len(values) > 4 else 0)
            total = sum(values)
            return idle, total
    raise ValueError("Unable to find aggregate 'cpu' line in /proc/stat")


def get_cpu_usage(sample_interval: float = 0.5, proc_stat_path: Path = Path("/proc/stat")) -> float:
    """Measure CPU utilization percentage using two samples of /proc/stat."""
    if not proc_stat_path.exists():
        raise FileNotFoundError(f"{proc_stat_path} not found (Linux /proc filesystem required)")
    idle1, total1 = parse_cpu_stat(proc_stat_path.read_text(encoding="utf-8"))
    time.sleep(sample_interval)
    idle2, total2 = parse_cpu_stat(proc_stat_path.read_text(encoding="utf-8"))

    total_delta = total2 - total1
    idle_delta = idle2 - idle1
    if total_delta <= 0:
        return 0.0
    usage = (1.0 - (idle_delta / total_delta)) * 100.0
    return round(max(0.0, min(100.0, usage)), 2)


def parse_meminfo(content: str) -> Dict[str, int]:
    """Parse /proc/meminfo values (in kB)."""
    info: Dict[str, int] = {}
    for line in content.splitlines():
        if ":" not in line:
            continue
        key, rest = line.split(":", 1)
        fields = rest.strip().split()
        if fields and fields[0].isdigit():
            info[key.strip()] = int(fields[0])
    return info


def get_memory_usage(proc_meminfo_path: Path = Path("/proc/meminfo")) -> Dict[str, float]:
    """Return memory usage stats (percent, total_mb, used_mb, available_mb)."""
    if not proc_meminfo_path.exists():
        raise FileNotFoundError(f"{proc_meminfo_path} not found (Linux /proc filesystem required)")
    meminfo = parse_meminfo(proc_meminfo_path.read_text(encoding="utf-8"))
    total_kb = meminfo.get("MemTotal", 0)
    if total_kb <= 0:
        raise ValueError("Invalid MemTotal in /proc/meminfo")

    if "MemAvailable" in meminfo:
        available_kb = meminfo["MemAvailable"]
    else:
        available_kb = (
            meminfo.get("MemFree", 0)
            + meminfo.get("Buffers", 0)
            + meminfo.get("Cached", 0)
        )

    used_kb = max(0, total_kb - available_kb)
    percent = round((used_kb / total_kb) * 100.0, 2)
    return {
        "percent": percent,
        "total_mb": round(total_kb / 1024.0, 2),
        "used_mb": round(used_kb / 1024.0, 2),
        "available_mb": round(available_kb / 1024.0, 2),
    }


def get_disk_usage(paths: List[str]) -> Dict[str, Dict[str, float]]:
    """Return disk usage stats per mount path."""
    results: Dict[str, Dict[str, float]] = {}
    for path in paths:
        usage = shutil.disk_usage(path)
        percent = round((usage.used / usage.total) * 100.0, 2) if usage.total > 0 else 0.0
        results[path] = {
            "percent": percent,
            "total_gb": round(usage.total / (1024**3), 2),
            "used_gb": round(usage.used / (1024**3), 2),
            "free_gb": round(usage.free / (1024**3), 2),
        }
    return results


def get_running_processes(proc_root: Path = Path("/proc")) -> List[Dict[str, str]]:
    """Enumerate running processes from /proc/<pid>/comm and cmdline."""
    processes: List[Dict[str, str]] = []
    if not proc_root.exists():
        return processes

    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        pid = entry.name
        try:
            comm = (entry / "comm").read_text(encoding="utf-8", errors="ignore").strip()
            raw_cmd = (entry / "cmdline").read_bytes()
            cmdline = raw_cmd.replace(b"\x00", b" ").decode("utf-8", errors="ignore").strip()
            processes.append({"pid": pid, "name": comm, "cmdline": cmdline or comm})
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            continue
    return processes


def evaluate_health(
    cpu_percent: float,
    memory: Dict[str, float],
    disks: Dict[str, Dict[str, float]],
    processes: List[Dict[str, str]],
    cpu_threshold: float,
    mem_threshold: float,
    disk_threshold: float,
    max_processes: int,
    required_processes: List[str],
) -> List[str]:
    """Evaluate collected metrics against thresholds and return alert messages."""
    alerts: List[str] = []

    if cpu_percent > cpu_threshold:
        alerts.append(f"HIGH CPU USAGE: {cpu_percent:.2f}% (threshold: {cpu_threshold:.2f}%)")

    mem_percent = memory["percent"]
    if mem_percent > mem_threshold:
        alerts.append(
            f"HIGH MEMORY USAGE: {mem_percent:.2f}% "
            f"({memory['used_mb']:.1f}/{memory['total_mb']:.1f} MB, threshold: {mem_threshold:.2f}%)"
        )

    for mount, stats in disks.items():
        if stats["percent"] > disk_threshold:
            alerts.append(
                f"HIGH DISK USAGE on '{mount}': {stats['percent']:.2f}% "
                f"({stats['used_gb']:.2f}/{stats['total_gb']:.2f} GB, threshold: {disk_threshold:.2f}%)"
            )

    proc_count = len(processes)
    if max_processes > 0 and proc_count > max_processes:
        alerts.append(f"HIGH PROCESS COUNT: {proc_count} running (threshold: {max_processes})")

    for req in required_processes:
        req_clean = req.strip()
        if not req_clean:
            continue
        found = any(
            req_clean.lower() == p["name"].lower() or req_clean.lower() in p["cmdline"].lower()
            for p in processes
        )
        if not found:
            alerts.append(f"MISSING REQUIRED PROCESS: '{req_clean}' is not running")

    return alerts


def run_check(args: argparse.Namespace, logger: logging.Logger) -> int:
    timestamp = dt.datetime.now(dt.timezone.utc).isoformat()
    cpu_percent = get_cpu_usage(sample_interval=args.sample_interval)
    memory = get_memory_usage()
    disks = get_disk_usage(args.disk_paths)
    processes = get_running_processes()

    required = [p.strip() for p in args.required_processes.split(",") if p.strip()]
    alerts = evaluate_health(
        cpu_percent=cpu_percent,
        memory=memory,
        disks=disks,
        processes=processes,
        cpu_threshold=args.cpu_threshold,
        mem_threshold=args.mem_threshold,
        disk_threshold=args.disk_threshold,
        max_processes=args.max_processes,
        required_processes=required,
    )

    snapshot = {
        "timestamp": timestamp,
        "hostname": platform.node(),
        "status": "ALERT" if alerts else "HEALTHY",
        "cpu_percent": cpu_percent,
        "memory": memory,
        "disks": disks,
        "process_count": len(processes),
        "thresholds": {
            "cpu_percent": args.cpu_threshold,
            "memory_percent": args.mem_threshold,
            "disk_percent": args.disk_threshold,
            "max_processes": args.max_processes,
            "required_processes": required,
        },
        "alerts": alerts,
    }

    disk_summary = ", ".join(f"{m}={s['percent']:.1f}%" for m, s in disks.items())
    logger.info(
        "Health snapshot | host=%s status=%s cpu=%.1f%% mem=%.1f%% (%.0f/%.0f MB) disk=[%s] procs=%d",
        snapshot["hostname"],
        snapshot["status"],
        cpu_percent,
        memory["percent"],
        memory["used_mb"],
        memory["total_mb"],
        disk_summary,
        len(processes),
    )

    for alert in alerts:
        logger.warning("ALERT: %s", alert)

    if args.json_report:
        report_path = Path(args.json_report)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(snapshot, indent=2) + "\n", encoding="utf-8")

    return 1 if alerts else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Monitor Linux CPU, memory, disk usage, and running processes."
    )
    parser.add_argument(
        "--cpu-threshold",
        type=float,
        default=float(os.getenv("CPU_THRESHOLD", "80")),
        help="Alert threshold for CPU usage percentage (default: 80).",
    )
    parser.add_argument(
        "--mem-threshold",
        type=float,
        default=float(os.getenv("MEM_THRESHOLD", "80")),
        help="Alert threshold for memory usage percentage (default: 80).",
    )
    parser.add_argument(
        "--disk-threshold",
        type=float,
        default=float(os.getenv("DISK_THRESHOLD", "80")),
        help="Alert threshold for disk usage percentage (default: 80).",
    )
    parser.add_argument(
        "--disk-paths",
        nargs="+",
        default=os.getenv("DISK_PATHS", "/").split(","),
        help="Mount paths to check for disk usage (default: /).",
    )
    parser.add_argument(
        "--max-processes",
        type=int,
        default=int(os.getenv("MAX_PROCESSES", "500")),
        help="Alert threshold for total running processes (0 to disable, default: 500).",
    )
    parser.add_argument(
        "--required-processes",
        default=os.getenv("REQUIRED_PROCESSES", ""),
        help="Comma-separated list of process names that must be running.",
    )
    parser.add_argument(
        "--sample-interval",
        type=float,
        default=float(os.getenv("SAMPLE_INTERVAL", "0.5")),
        help="Seconds between /proc/stat CPU samples (default: 0.5).",
    )
    parser.add_argument(
        "--log-file",
        default=os.getenv("HEALTH_LOG_FILE", "logs/system_health.log"),
        help="Path to log file for health snapshots and alerts.",
    )
    parser.add_argument(
        "--json-report",
        default=os.getenv("HEALTH_JSON_REPORT", ""),
        help="Optional path to write the latest health snapshot as JSON.",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=0.0,
        help="Run continuously every N seconds (default: 0 = run once and exit).",
    )
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    log_path = Path(args.log_file) if args.log_file else None
    logger = configure_logger(log_path)

    try:
        if args.interval <= 0:
            return run_check(args, logger)

        logger.info("Starting continuous health monitoring every %.1fs (Ctrl+C to stop)...", args.interval)
        while True:
            run_check(args, logger)
            time.sleep(args.interval)
    except KeyboardInterrupt:
        logger.info("Monitoring stopped by user.")
        return 0
    finally:
        close_logger_handlers(logger)


if __name__ == "__main__":
    raise SystemExit(main())
