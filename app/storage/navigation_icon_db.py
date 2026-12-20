from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from contextlib import contextmanager
from app.storage.migration_backup import created_this_run


DEFAULT_PROVIDER = "https://api.iconify.design"
DEFAULT_CACHE_LIMIT = 32 * 1024 * 1024
MAX_ICON_BYTES = 512 * 1024
MAX_METADATA_BYTES = 16 * 1024


class NavigationIconStoreError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class NavigationIconStore:
    """Additive SQLite metadata and bounded local cache for selected navigation icons."""

    def __init__(self, path: Path | str, max_cache_bytes: int = DEFAULT_CACHE_LIMIT):
        self.path = Path(path)
        self.max_cache_bytes = max(1024 * 1024, min(int(max_cache_bytes), 256 * 1024 * 1024))
        self._lock = threading.RLock()
        self.initialize()

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=20, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=10000")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    @contextmanager
    def _connection(self):
        conn = self._connect()
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _backup_before_migration(self) -> None:
        if created_this_run(self.path):
            return
        if not self.path.exists() or self.path.stat().st_size == 0:
            return
        stamp = int(time.time())
        backup = self.path.with_name(f"{self.path.name}.pre-t05-4-icons-{stamp}.bak")
        suffix = 0
        while backup.exists():
            suffix += 1
            backup = self.path.with_name(f"{self.path.name}.pre-t05-4-icons-{stamp}-{suffix}.bak")
        source = sqlite3.connect(self.path, timeout=20)
        target = sqlite3.connect(backup)
        try:
            source.backup(target)
            target.commit()
        finally:
            target.close()
            source.close()

    def initialize(self) -> None:
        with self._lock:
            existed = self.path.exists() and self.path.stat().st_size > 0
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='navigation_icon_schema_version'"
                ).fetchone()
                if row is None and existed:
                    conn.close()
                    self._backup_before_migration()
                    conn = self._connect()
                with conn:
                    conn.executescript(
                        """
                        CREATE TABLE IF NOT EXISTS navigation_icon_schema_version (
                            singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                            version INTEGER NOT NULL,
                            updated_at INTEGER NOT NULL
                        );
                        CREATE TABLE IF NOT EXISTS navigation_icon_cache (
                            cache_id TEXT PRIMARY KEY,
                            icon_ref TEXT NOT NULL UNIQUE,
                            mime_type TEXT NOT NULL,
                            content BLOB NOT NULL,
                            metadata_json TEXT NOT NULL DEFAULT '{}',
                            sha256 TEXT NOT NULL,
                            size_bytes INTEGER NOT NULL,
                            source TEXT NOT NULL,
                            created_at INTEGER NOT NULL,
                            accessed_at INTEGER NOT NULL
                        );
                        CREATE INDEX IF NOT EXISTS idx_navigation_icon_cache_lru
                            ON navigation_icon_cache(accessed_at, created_at);
                        CREATE INDEX IF NOT EXISTS idx_navigation_icon_cache_sha
                            ON navigation_icon_cache(sha256);
                        CREATE TABLE IF NOT EXISTS navigation_icon_settings (
                            setting_key TEXT PRIMARY KEY,
                            setting_value TEXT NOT NULL,
                            updated_at INTEGER NOT NULL
                        );
                        INSERT INTO navigation_icon_schema_version(singleton,version,updated_at)
                        VALUES(1,1,strftime('%s','now'))
                        ON CONFLICT(singleton) DO UPDATE SET
                            version=MAX(navigation_icon_schema_version.version,1),
                            updated_at=excluded.updated_at;
                        """
                    )
            finally:
                conn.close()

    @staticmethod
    def _encode_metadata(metadata: dict[str, Any] | None) -> str:
        value = metadata if isinstance(metadata, dict) else {}
        try:
            encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        except (TypeError, ValueError) as exc:
            raise NavigationIconStoreError("invalid_icon_metadata", "Icon metadata must be JSON serializable", 422) from exc
        if len(encoded.encode("utf-8")) > MAX_METADATA_BYTES:
            raise NavigationIconStoreError("icon_metadata_too_large", "Icon metadata exceeds 16 KiB", 422)
        return encoded

    @staticmethod
    def _decode_metadata(value: str | None) -> dict[str, Any]:
        try:
            decoded = json.loads(value or "{}")
        except (TypeError, json.JSONDecodeError):
            return {}
        return decoded if isinstance(decoded, dict) else {}

    @staticmethod
    def _navigation_cards_table_exists(conn: sqlite3.Connection) -> bool:
        return conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='navigation_cards'"
        ).fetchone() is not None

    def _is_referenced(self, conn: sqlite3.Connection, icon_ref: str) -> bool:
        if not self._navigation_cards_table_exists(conn):
            return False
        return conn.execute(
            "SELECT 1 FROM navigation_cards WHERE icon_ref=? LIMIT 1", (icon_ref,)
        ).fetchone() is not None

    def _evict_until_fits(self, conn: sqlite3.Connection, incoming: int) -> None:
        used = int(conn.execute("SELECT COALESCE(SUM(size_bytes),0) FROM navigation_icon_cache").fetchone()[0])
        if incoming > self.max_cache_bytes:
            raise NavigationIconStoreError("icon_cache_item_too_large", "Icon exceeds the local cache limit", 413)
        if used + incoming <= self.max_cache_bytes:
            return
        rows = conn.execute(
            "SELECT cache_id,icon_ref,size_bytes FROM navigation_icon_cache ORDER BY accessed_at ASC, created_at ASC"
        ).fetchall()
        for row in rows:
            if self._is_referenced(conn, row["icon_ref"]):
                continue
            conn.execute("DELETE FROM navigation_icon_cache WHERE cache_id=?", (row["cache_id"],))
            used -= int(row["size_bytes"])
            if used + incoming <= self.max_cache_bytes:
                return
        raise NavigationIconStoreError(
            "icon_cache_full",
            "The icon cache is full; remove unused cached icons before importing another icon",
            507,
        )

    def put_icon(self, content: bytes, mime_type: str, metadata: dict[str, Any] | None, source: str, sha256: str) -> dict[str, Any]:
        if not isinstance(content, bytes) or not content or len(content) > MAX_ICON_BYTES:
            raise NavigationIconStoreError("invalid_icon_content", "Icon content must be between 1 byte and 512 KiB", 413)
        if mime_type not in {"image/svg+xml", "image/png", "image/jpeg", "image/webp", "image/x-icon"}:
            raise NavigationIconStoreError("invalid_icon_type", "Unsupported icon media type", 415)
        if not isinstance(sha256, str) or len(sha256) != 64 or hashlib.sha256(content).hexdigest() != sha256:
            raise NavigationIconStoreError("invalid_icon_hash", "Icon content hash does not match the supplied bytes", 422)
        metadata_json = self._encode_metadata(metadata)
        now = int(time.time())
        cache_id = str(uuid.uuid4())
        icon_ref = "cache:" + cache_id
        with self._lock, self._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._evict_until_fits(conn, len(content))
            conn.execute(
                """INSERT INTO navigation_icon_cache(
                    cache_id,icon_ref,mime_type,content,metadata_json,sha256,size_bytes,source,created_at,accessed_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (cache_id, icon_ref, mime_type, sqlite3.Binary(content), metadata_json, sha256,
                 len(content), source[:32], now, now),
            )
            conn.commit()
        return {"cache_id": cache_id, "icon_ref": icon_ref, "mime_type": mime_type,
                "size_bytes": len(content), "sha256": sha256, "metadata": metadata or {}, "created_at": now}

    def get_icon(self, cache_id: str) -> dict[str, Any] | None:
        with self._lock, self._connection() as conn:
            row = conn.execute("SELECT * FROM navigation_icon_cache WHERE cache_id=?", (cache_id,)).fetchone()
            if row is None:
                return None
            conn.execute("UPDATE navigation_icon_cache SET accessed_at=? WHERE cache_id=?", (int(time.time()), cache_id))
            conn.commit()
            return {"cache_id": row["cache_id"], "icon_ref": row["icon_ref"], "mime_type": row["mime_type"],
                    "content": bytes(row["content"]), "metadata": self._decode_metadata(row["metadata_json"]),
                    "sha256": row["sha256"], "size_bytes": int(row["size_bytes"]), "source": row["source"],
                    "created_at": int(row["created_at"])}

    def get_by_ref(self, icon_ref: str) -> dict[str, Any] | None:
        if not isinstance(icon_ref, str) or not icon_ref.startswith("cache:"):
            return None
        return self.get_icon(icon_ref.split(":", 1)[1])

    def delete_icon(self, cache_id: str) -> dict[str, Any]:
        with self._lock, self._connection() as conn:
            row = conn.execute("SELECT icon_ref FROM navigation_icon_cache WHERE cache_id=?", (cache_id,)).fetchone()
            if row is None:
                raise NavigationIconStoreError("icon_not_found", "Cached icon was not found", 404)
            if self._is_referenced(conn, row["icon_ref"]):
                raise NavigationIconStoreError("icon_in_use", "This icon is used by a navigation card and cannot be deleted", 409)
            conn.execute("DELETE FROM navigation_icon_cache WHERE cache_id=?", (cache_id,))
            conn.commit()
        return {"deleted": True, "cache_id": cache_id}

    def stats(self) -> dict[str, Any]:
        with self._lock, self._connection() as conn:
            row = conn.execute("SELECT COUNT(*) AS count, COALESCE(SUM(size_bytes),0) AS bytes FROM navigation_icon_cache").fetchone()
            return {"items": int(row["count"]), "used_bytes": int(row["bytes"]),
                    "limit_bytes": self.max_cache_bytes,
                    "available_bytes": max(0, self.max_cache_bytes - int(row["bytes"]))}

    def get_setting(self, key: str, default: str = "") -> str:
        with self._lock, self._connection() as conn:
            row = conn.execute("SELECT setting_value FROM navigation_icon_settings WHERE setting_key=?", (key,)).fetchone()
            return str(row[0]) if row else default

    def set_setting(self, key: str, value: str) -> None:
        now = int(time.time())
        with self._lock, self._connection() as conn:
            conn.execute(
                "INSERT INTO navigation_icon_settings(setting_key,setting_value,updated_at) VALUES(?,?,?) "
                "ON CONFLICT(setting_key) DO UPDATE SET setting_value=excluded.setting_value,updated_at=excluded.updated_at",
                (key, value, now),
            )
            conn.commit()
