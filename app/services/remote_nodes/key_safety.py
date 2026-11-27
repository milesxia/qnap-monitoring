from __future__ import annotations

import os
import sqlite3
import stat
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet


def _read_key(path: Path) -> bytes:
    if path.is_symlink():
        raise RuntimeError("secret_key_symlink_rejected")
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
            raise RuntimeError("secret_key_permissions_invalid")
        key = os.read(fd, 4096)
        Fernet(key)
        return key
    finally:
        os.close(fd)


def _publish_key(path: Path) -> bytes:
    key = Fernet.generate_key()
    fd, temporary = tempfile.mkstemp(prefix="." + path.name + "-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(key)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temporary, path, follow_symlinks=False)
            return key
        except FileExistsError:
            return _read_key(path)
    finally:
        try:
            Path(temporary).unlink()
        except FileNotFoundError:
            pass


def _has_encrypted_rows(db_path: Path, table: str, column: str) -> bool:
    if not db_path.exists() or db_path.stat().st_size == 0:
        return False
    uri = "file:" + str(db_path.resolve()) + "?mode=ro"
    try:
        db = sqlite3.connect(uri, uri=True, timeout=5)
        try:
            exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
            if not exists:
                return False
            row = db.execute(f"SELECT COUNT(*) FROM {table} WHERE {column} IS NOT NULL AND {column}<>''").fetchone()
            return bool(row and row[0])
        finally:
            db.close()
    except sqlite3.DatabaseError as exc:
        # A non-empty database that cannot be inspected is not safe to treat as empty.
        raise RuntimeError("secret_database_unreadable_key_creation_refused") from exc


def _safe_secretbox_load_key(self) -> bytes:
    path = self.key_path
    if path.is_symlink():
        raise RuntimeError("integration_key_symlink_rejected")
    if path.exists():
        return _read_key(path)
    db_path = self.data_dir / "integrations.db"
    if _has_encrypted_rows(db_path, "integration_instances", "credentials_encrypted"):
        raise RuntimeError("integration_key_missing_existing_ciphertext_preserved")
    return _publish_key(path)


def _safe_notification_load_key(self) -> bytes:
    path = self.key_path
    if path.is_symlink():
        raise RuntimeError("notification_key_symlink_rejected")
    if path.exists():
        return _read_key(path)
    db_path = getattr(self.store, "db_path", None)
    if db_path and _has_encrypted_rows(Path(db_path), "notification_channels", "config_encrypted"):
        raise RuntimeError("notification_key_missing_existing_ciphertext_preserved")
    return _publish_key(path)


def install_key_safety_hooks() -> dict:
    installed = {}
    try:
        from app.services.integration_engine.security import SecretBox
        if not getattr(SecretBox._load_key, "_qnap_fail_closed", False):
            SecretBox._load_key = _safe_secretbox_load_key
            SecretBox._load_key._qnap_fail_closed = True
        installed["integrations"] = True
    except Exception:
        installed["integrations"] = False
    try:
        from app.services.notification_manager import NotificationManager
        if not getattr(NotificationManager._load_key, "_qnap_fail_closed", False):
            NotificationManager._load_key = _safe_notification_load_key
            NotificationManager._load_key._qnap_fail_closed = True
        installed["notifications"] = True
    except Exception:
        installed["notifications"] = False
    return installed
