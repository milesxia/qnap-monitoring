"""Restore a backup from the browser.

The database files can only be replaced while the web process is stopped, so a
restore is done in two steps:

1. ``store`` then ``check``: the uploaded archive is written to a private
   folder in the data directory and checked with its password (decrypted,
   manifest verified). The password is not stored.
2. ``schedule``: after the administrator confirms the archive's SHA256, a
   private request file (mode 0600) holds the password and the SHA256, and the
   web process exits. Supervisor starts it again; before anything opens a
   database, ``run_pending`` performs the normal offline restore (with its
   pre-restore snapshot and automatic rollback), then deletes the request file
   and the archive and writes the outcome for the settings page.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any

from .backup import MAX_ARCHIVE_BYTES, BackupError, inspect_native, restore_native

FOLDER = ".qnap-restore"
ARCHIVE = "staged.qmb"
REQUEST = "request.json"
RESULT = "last-result.json"
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def _folder(data_dir: Path) -> Path:
    path = Path(data_dir) / FOLDER
    path.mkdir(mode=0o700, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def _write_private(path: Path, data: bytes) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, path)


def _remove(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def store(data_dir: Path, content: bytes) -> dict[str, Any]:
    """Keep the uploaded archive privately until it is checked or discarded."""
    if not content:
        raise BackupError("empty_archive", "The uploaded file is empty.")
    if len(content) > MAX_ARCHIVE_BYTES:
        raise BackupError("size_limit", "The backup is larger than the restore limit.")
    folder = _folder(data_dir)
    _remove(folder / REQUEST)
    _write_private(folder / ARCHIVE, content)
    return {"bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()}


def check(data_dir: Path, password: str) -> dict[str, Any]:
    """Decrypt and verify the staged archive; the password is not stored."""
    target = _folder(data_dir) / ARCHIVE
    if not target.is_file():
        raise BackupError("nothing_staged", "Upload the backup again.")
    summary = inspect_native(target, password)
    if summary["purpose"] != "backup":
        raise BackupError("not_a_backup", "This archive is not a regular backup.")
    return {
        "sha256": summary["sha256"],
        "created_at": summary.get("created_at"),
        "file_count": summary["file_count"],
        "expanded_bytes": summary["expanded_bytes"],
        "files": [item["relative_path"] for item in summary["files"] if item.get("relative_path")],
        "external_key_dependencies": summary.get("external_key_dependencies", []),
    }


def discard(data_dir: Path) -> None:
    folder = _folder(data_dir)
    _remove(folder / ARCHIVE)
    _remove(folder / REQUEST)


def schedule(data_dir: Path, password: str, sha256: str) -> dict[str, Any]:
    folder = _folder(data_dir)
    archive = folder / ARCHIVE
    if not _HEX64.fullmatch(str(sha256 or "")):
        raise BackupError("restore_confirmation_required", "Confirm the archive SHA256.")
    if not archive.is_file():
        raise BackupError("nothing_staged", "Upload the backup again.")
    if hashlib.sha256(archive.read_bytes()).hexdigest() != sha256:
        raise BackupError("restore_archive_changed", "The staged archive differs from the confirmed SHA256.")
    inspect_native(archive, password)
    _write_private(folder / REQUEST, json.dumps({"sha256": sha256, "password": password, "requested_at": int(time.time())}).encode())
    return {"scheduled": True}


def pending(data_dir: Path) -> bool:
    return (Path(data_dir) / FOLDER / REQUEST).is_file()


def run_pending(data_dir: Path) -> dict[str, Any] | None:
    """Call at startup before the runtime lock and before any database opens."""
    folder = Path(data_dir) / FOLDER
    request_path = folder / REQUEST
    if not request_path.is_file():
        return None
    archive = folder / ARCHIVE
    outcome: dict[str, Any]
    try:
        request = json.loads(request_path.read_text(encoding="utf-8"))
        _remove(request_path)
        result = restore_native(Path(data_dir), archive, str(request.get("password", "")), str(request.get("sha256", "")), confirm_restore=True)
        outcome = {"status": "restored", "finished_at": int(time.time()), "transaction_id": result.get("transaction_id"), "file_count": result.get("file_count")}
    except BackupError as exc:
        outcome = {"status": "failed", "finished_at": int(time.time()), "code": exc.code, "message": exc.message}
    except Exception as exc:  # never keep the web process from starting
        outcome = {"status": "failed", "finished_at": int(time.time()), "code": type(exc).__name__, "message": "Restore failed."}
    finally:
        _remove(request_path)
        _remove(archive)
    _write_private(folder / RESULT, json.dumps(outcome).encode())
    print(f"QNAP Monitoring backup restore: {outcome['status']}" + (f" ({outcome.get('code')})" if outcome.get("code") else ""), flush=True)
    return outcome


def last_result(data_dir: Path) -> dict[str, Any] | None:
    path = Path(data_dir) / FOLDER / RESULT
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None
