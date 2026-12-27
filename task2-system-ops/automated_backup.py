#!/usr/bin/env python3
"""Automated Directory Backup Solution (stdlib-only Python 3).

Archives a specified directory into a timestamped .tar.gz file with a SHA-256
checksum, transfers it to a local staging directory, a remote SSH server
(rsync/scp), or AWS S3 (via AWS CLI), applies optional retention cleanup, and
produces both a log entry and a structured success/failure report.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def close_logger_handlers(logger: logging.Logger) -> None:
    for handler in list(logger.handlers):
        handler.flush()
        handler.close()
        logger.removeHandler(handler)


def configure_logger(log_file: Optional[Path]) -> logging.Logger:
    logger = logging.getLogger("automated_backup")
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


def compute_sha256(file_path: Path) -> str:
    digest = hashlib.sha256()
    with file_path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def create_archive(source_dir: Path, archive_path: Path) -> Tuple[int, int]:
    """Create a .tar.gz archive of source_dir. Returns (file_count, size_bytes)."""
    if not source_dir.exists() or not source_dir.is_dir():
        raise FileNotFoundError(f"Source directory does not exist: {source_dir}")

    archive_path.parent.mkdir(parents=True, exist_ok=True)
    file_count = 0
    with tarfile.open(archive_path, "w:gz") as tar:
        for item in sorted(source_dir.rglob("*")):
            if item.is_file() or item.is_symlink():
                arcname = item.relative_to(source_dir.parent)
                tar.add(item, arcname=arcname, recursive=False)
                file_count += 1
        # Ensure empty source directories are still represented in the archive.
        if file_count == 0:
            tar.add(source_dir, arcname=source_dir.name, recursive=False)

    return file_count, archive_path.stat().st_size


def prune_old_backups(directory: Path, retention_days: int, prefix: str, logger: logging.Logger) -> List[str]:
    """Remove local .tar.gz backup archives older than retention_days."""
    if retention_days <= 0 or not directory.exists():
        return []

    cutoff = time.time() - (retention_days * 86400)
    removed: List[str] = []
    for candidate in directory.glob(f"{prefix}_*.tar.gz"):
        if candidate.is_file() and candidate.stat().st_mtime < cutoff:
            candidate.unlink()
            removed.append(str(candidate))
            logger.info("Pruned expired backup: %s", candidate)
    return removed


def transfer_local(archive_path: Path, dest_dir: Path, dry_run: bool) -> str:
    target = dest_dir / archive_path.name
    if not dry_run:
        dest_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(archive_path, target)
        checksum_file = target.with_suffix(target.suffix + ".sha256")
        checksum_file.write_text(f"{compute_sha256(target)}  {target.name}\n", encoding="utf-8")
    return str(target)


def transfer_ssh(
    archive_path: Path,
    remote_host: str,
    remote_user: str,
    remote_path: str,
    ssh_port: int,
    ssh_key: Optional[str],
    use_rsync: bool,
    dry_run: bool,
) -> str:
    if not remote_host or not remote_path:
        raise ValueError("SSH mode requires --remote-host and --remote-path")

    remote_target = f"{remote_user}@{remote_host}:{remote_path.rstrip('/')}/{archive_path.name}"
    if use_rsync:
        ssh_cmd = f"ssh -p {ssh_port}"
        if ssh_key:
            ssh_cmd += f" -i {ssh_key}"
        cmd = ["rsync", "-az", "--stats", "-e", ssh_cmd, str(archive_path), remote_target]
    else:
        cmd = ["scp", "-P", str(ssh_port)]
        if ssh_key:
            cmd.extend(["-i", ssh_key])
        cmd.extend([str(archive_path), remote_target])

    if dry_run:
        return f"DRY-RUN: {' '.join(cmd)}"

    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(
            f"SSH transfer failed (exit {result.returncode}): {result.stderr.strip() or result.stdout.strip()}"
        )
    return remote_target


def transfer_s3(archive_path: Path, s3_uri: str, dry_run: bool) -> str:
    if not s3_uri or not s3_uri.startswith("s3://"):
        raise ValueError("S3 mode requires --s3-uri starting with 's3://'")

    destination = f"{s3_uri.rstrip('/')}/{archive_path.name}"
    cmd = ["aws", "s3", "cp", str(archive_path), destination]
    if dry_run:
        return f"DRY-RUN: {' '.join(cmd)}"

    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(
            f"S3 upload failed (exit {result.returncode}): {result.stderr.strip() or result.stdout.strip()}"
        )
    return destination


def write_report(report: Dict[str, Any], report_path: Optional[Path], logger: logging.Logger) -> None:
    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    logger.info("========== BACKUP REPORT ==========")
    logger.info("Status      : %s", report["status"])
    logger.info("Mode        : %s%s", report["mode"], " (dry-run)" if report["dry_run"] else "")
    logger.info("Source      : %s", report["source"])
    logger.info("Destination : %s", report["destination"])
    logger.info("Archive     : %s", report["archive_name"])
    logger.info("Files       : %d", report["file_count"])
    logger.info("Size        : %.2f MB (%d bytes)", report["size_bytes"] / (1024 * 1024), report["size_bytes"])
    logger.info("SHA-256     : %s", report["sha256"])
    logger.info("Duration    : %.2fs", report["duration_seconds"])
    if report["pruned_files"]:
        logger.info("Pruned      : %d expired archive(s)", len(report["pruned_files"]))
    if report["error"]:
        logger.error("Error       : %s", report["error"])
    if report_path is not None:
        logger.info("Report file : %s", report_path)
    logger.info("===================================")


def run_backup(args: argparse.Namespace) -> int:
    started_at = dt.datetime.now(dt.timezone.utc)
    start_monotonic = time.monotonic()
    log_path = Path(args.log_file) if args.log_file else None
    report_path = Path(args.report_file) if args.report_file else None
    logger = configure_logger(log_path)

    source_dir = Path(args.source).resolve()
    prefix = args.prefix or source_dir.name
    timestamp_slug = started_at.strftime("%Y%m%d_%H%M%S")
    archive_name = f"{prefix}_{timestamp_slug}.tar.gz"

    report: Dict[str, Any] = {
        "timestamp": started_at.isoformat(),
        "status": "FAILED",
        "mode": args.mode,
        "dry_run": args.dry_run,
        "source": str(source_dir),
        "destination": "",
        "archive_name": archive_name,
        "file_count": 0,
        "size_bytes": 0,
        "sha256": "",
        "duration_seconds": 0.0,
        "pruned_files": [],
        "error": "",
    }

    try:
        with tempfile.TemporaryDirectory(prefix="wisecow_backup_") as tmp_dir:
            archive_path = Path(tmp_dir) / archive_name
            logger.info("Creating archive '%s' from '%s'...", archive_name, source_dir)
            file_count, size_bytes = create_archive(source_dir, archive_path)
            sha256 = compute_sha256(archive_path)

            report["file_count"] = file_count
            report["size_bytes"] = size_bytes
            report["sha256"] = sha256

            if args.mode == "local":
                dest_dir = Path(args.dest_dir).resolve()
                destination = transfer_local(archive_path, dest_dir, args.dry_run)
                if not args.dry_run:
                    report["pruned_files"] = prune_old_backups(dest_dir, args.retention_days, prefix, logger)
            elif args.mode == "ssh":
                destination = transfer_ssh(
                    archive_path=archive_path,
                    remote_host=args.remote_host,
                    remote_user=args.remote_user,
                    remote_path=args.remote_path,
                    ssh_port=args.ssh_port,
                    ssh_key=args.ssh_key or None,
                    use_rsync=args.use_rsync,
                    dry_run=args.dry_run,
                )
            elif args.mode == "s3":
                destination = transfer_s3(archive_path, args.s3_uri, args.dry_run)
            else:
                raise ValueError(f"Unsupported backup mode: {args.mode}")

            report["destination"] = destination
            report["status"] = "SUCCESS"
            exit_code = 0
    except Exception as exc:  # noqa: BLE001
        report["error"] = str(exc)
        exit_code = 1

    report["duration_seconds"] = round(time.monotonic() - start_monotonic, 3)
    try:
        write_report(report, report_path, logger)
    finally:
        close_logger_handlers(logger)
    return exit_code


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Automated directory backup to local storage, SSH server, or AWS S3."
    )
    parser.add_argument("--source", required=True, help="Directory path to back up.")
    parser.add_argument(
        "--mode",
        choices=["local", "ssh", "s3"],
        default=os.getenv("BACKUP_MODE", "local"),
        help="Backup destination backend (default: local).",
    )
    parser.add_argument(
        "--prefix",
        default=os.getenv("BACKUP_PREFIX", ""),
        help="Archive filename prefix (defaults to source directory name).",
    )
    parser.add_argument(
        "--dest-dir",
        default=os.getenv("BACKUP_DEST_DIR", "backups"),
        help="Destination directory for local mode (default: backups).",
    )
    parser.add_argument(
        "--remote-host",
        default=os.getenv("BACKUP_REMOTE_HOST", ""),
        help="Remote hostname/IP for ssh mode.",
    )
    parser.add_argument(
        "--remote-user",
        default=os.getenv("BACKUP_REMOTE_USER", os.getenv("USER", "ubuntu")),
        help="Remote SSH user (default: current USER or ubuntu).",
    )
    parser.add_argument(
        "--remote-path",
        default=os.getenv("BACKUP_REMOTE_PATH", ""),
        help="Remote destination directory for ssh mode.",
    )
    parser.add_argument(
        "--ssh-port",
        type=int,
        default=int(os.getenv("BACKUP_SSH_PORT", "22")),
        help="SSH port (default: 22).",
    )
    parser.add_argument(
        "--ssh-key",
        default=os.getenv("BACKUP_SSH_KEY", ""),
        help="Path to SSH private key file.",
    )
    parser.add_argument(
        "--use-rsync",
        action="store_true",
        help="Use rsync over SSH instead of scp.",
    )
    parser.add_argument(
        "--s3-uri",
        default=os.getenv("BACKUP_S3_URI", ""),
        help="Target S3 URI prefix (e.g. s3://my-bucket/backups/).",
    )
    parser.add_argument(
        "--retention-days",
        type=int,
        default=int(os.getenv("BACKUP_RETENTION_DAYS", "7")),
        help="Delete local backup archives older than N days (0 to disable, default: 7).",
    )
    parser.add_argument(
        "--log-file",
        default=os.getenv("BACKUP_LOG_FILE", "logs/backup.log"),
        help="Path to log file (default: logs/backup.log).",
    )
    parser.add_argument(
        "--report-file",
        default=os.getenv("BACKUP_REPORT_FILE", "logs/backup_report.json"),
        help="Path to JSON report output (default: logs/backup_report.json).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Create archive and compute checksum without transferring files.",
    )
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return run_backup(args)


if __name__ == "__main__":
    raise SystemExit(main())
