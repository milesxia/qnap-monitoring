from __future__ import annotations

import os
import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator
from app.storage.migration_backup import created_this_run


class NavigationIdentityError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _now() -> int:
    return int(time.time())


def _valid_container_id(value: Any) -> str:
    import re

    text = str(value or "").strip().lower()
    if not re.fullmatch(r"[a-f0-9]{12,64}", text):
        raise NavigationIdentityError("invalid_container_id", "A Docker container ID must contain 12-64 hexadecimal characters", 422)
    return text


def _valid_identity_key(value: Any) -> str:
    import re

    text = str(value or "").strip().casefold()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.:/-]{0,190}", text):
        raise NavigationIdentityError("invalid_identity_key", "Identity key must contain 1-191 safe characters", 422)
    return text


def _decode_json(value: Any) -> dict[str, Any]:
    try:
        decoded = json.loads(value or "{}")
    except (TypeError, json.JSONDecodeError):
        return {}
    return decoded if isinstance(decoded, dict) else {}


def _encode_fingerprint(value: Any) -> str:
    if not isinstance(value, dict):
        return "{}"
    allowed = {"name", "image_repo", "ports_sig", "mounts_sig", "networks_sig", "compose_sig"}
    clean = {key: str(value.get(key, ""))[:256] for key in allowed}
    payload = json.dumps(clean, ensure_ascii=False, separators=(",", ":"))
    return payload if len(payload.encode("utf-8")) <= 2048 else "{}"


class NavigationIdentityStore:
    """Stable application-to-card identity, independent of Docker container IDs."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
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
    def _connection(self) -> Iterator[sqlite3.Connection]:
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
        source = None
        destination = None
        try:
            source = sqlite3.connect(str(self.path), timeout=20)
            tables = {
                row[0] for row in source.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            required = {
                "navigation_identity_schema_version",
                "navigation_container_identities",
                "navigation_container_identity_history",
            }
            version = 0
            if "navigation_identity_schema_version" in tables:
                try:
                    version_row = source.execute("SELECT version FROM navigation_identity_schema_version WHERE singleton=1").fetchone()
                    version = int(version_row[0]) if version_row else 0
                except sqlite3.Error:
                    version = 0
            if required.issubset(tables) and version >= 2:
                return
            stamp = int(time.time())
            backup_path = self.path.with_name(f"{self.path.name}.pre-t05-3-identity-v3-{stamp}.bak")
            suffix = 1
            while backup_path.exists():
                backup_path = self.path.with_name(f"{self.path.name}.pre-t05-3-identity-v3-{stamp}-{suffix}.bak")
                suffix += 1
            destination = sqlite3.connect(str(backup_path), timeout=20)
            source.backup(destination)
            destination.close()
            destination = None
            os.chmod(backup_path, 0o600)
        except Exception as exc:
            raise NavigationIdentityError(
                "database_backup_failed",
                "The application database could not be backed up; navigation identity migration was not started",
                503,
            ) from exc
        finally:
            if destination is not None:
                destination.close()
            if source is not None:
                source.close()

    def initialize(self) -> None:
        with self._lock:
            self._backup_before_migration()
        with self._lock, self._connection() as conn:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS navigation_identity_schema_version (
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                    version INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                )"""
            )
            conn.execute(
                """CREATE TABLE IF NOT EXISTS navigation_container_identities (
                    identity_id TEXT PRIMARY KEY,
                    node_id TEXT NOT NULL DEFAULT 'local',
                    identity_key TEXT NOT NULL,
                    identity_source TEXT NOT NULL CHECK(identity_source IN ('app_label','compose','manual','container_metadata')),
                    card_id TEXT NOT NULL,
                    current_container_id TEXT NOT NULL,
                    project_name TEXT,
                    service_name TEXT,
                    container_name TEXT,
                    fingerprint_json TEXT NOT NULL DEFAULT '{}',
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    UNIQUE(node_id, identity_key),
                    UNIQUE(node_id, current_container_id),
                    UNIQUE(card_id)
                )"""
            )
            conn.execute(
                """CREATE TABLE IF NOT EXISTS navigation_container_identity_history (
                    history_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    identity_id TEXT,
                    node_id TEXT NOT NULL DEFAULT 'local',
                    card_id TEXT NOT NULL,
                    identity_key TEXT,
                    old_container_id TEXT NOT NULL,
                    new_container_id TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                )"""
            )
            # Upgrade T05.3 V2 databases additively. Rebuild only this new identity table
            # to extend its source enum; existing navigation/Lucky/settings rows are untouched.
            table_sql_row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='navigation_container_identities'").fetchone()
            table_sql = str(table_sql_row[0] or "") if table_sql_row else ""
            columns = {row[1] for row in conn.execute("PRAGMA table_info(navigation_container_identities)").fetchall()}
            if "container_metadata" not in table_sql or "fingerprint_json" not in columns:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("""CREATE TABLE navigation_container_identities_v3 (
                    identity_id TEXT PRIMARY KEY,
                    node_id TEXT NOT NULL DEFAULT 'local',
                    identity_key TEXT NOT NULL,
                    identity_source TEXT NOT NULL CHECK(identity_source IN ('app_label','compose','manual','container_metadata')),
                    card_id TEXT NOT NULL,
                    current_container_id TEXT NOT NULL,
                    project_name TEXT,
                    service_name TEXT,
                    container_name TEXT,
                    fingerprint_json TEXT NOT NULL DEFAULT '{}',
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    UNIQUE(node_id, identity_key),
                    UNIQUE(node_id, current_container_id),
                    UNIQUE(card_id)
                )""")
                old_columns = {row[1] for row in conn.execute("PRAGMA table_info(navigation_container_identities)").fetchall()}
                fingerprint_expr = "fingerprint_json" if "fingerprint_json" in old_columns else "'{}'"
                conn.execute(f"""INSERT INTO navigation_container_identities_v3(
                    identity_id,node_id,identity_key,identity_source,card_id,current_container_id,
                    project_name,service_name,container_name,fingerprint_json,created_at,updated_at
                ) SELECT identity_id,node_id,identity_key,identity_source,card_id,current_container_id,
                    project_name,service_name,container_name,{fingerprint_expr},created_at,updated_at
                  FROM navigation_container_identities""")
                conn.execute("DROP TABLE navigation_container_identities")
                conn.execute("ALTER TABLE navigation_container_identities_v3 RENAME TO navigation_container_identities")
                conn.commit()
            conn.execute("CREATE INDEX IF NOT EXISTS idx_navigation_identity_card ON navigation_container_identities(card_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_navigation_identity_key ON navigation_container_identities(node_id,identity_key)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_navigation_identity_history_card ON navigation_container_identity_history(card_id,created_at DESC)")
            conn.execute(
                "INSERT INTO navigation_identity_schema_version(singleton,version,updated_at) VALUES(1,2,?) "
                "ON CONFLICT(singleton) DO UPDATE SET version=MAX(navigation_identity_schema_version.version,2),updated_at=excluded.updated_at",
                (_now(),),
            )
            conn.commit()

    @staticmethod
    def _decode(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "identity_id": row["identity_id"],
            "node_id": row["node_id"],
            "identity_key": row["identity_key"],
            "identity_source": row["identity_source"],
            "card_id": row["card_id"],
            "current_container_id": row["current_container_id"],
            "project_name": row["project_name"],
            "service_name": row["service_name"],
            "container_name": row["container_name"],
            "fingerprint": _decode_json(row["fingerprint_json"]),
            "created_at": int(row["created_at"]),
            "updated_at": int(row["updated_at"]),
        }

    def bind_card(
        self,
        card_id: str,
        identity_key: str,
        identity_source: str,
        *,
        expected_container_id: str | None = None,
        project_name: str | None = None,
        service_name: str | None = None,
        container_name: str | None = None,
        fingerprint: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        key = _valid_identity_key(identity_key)
        if identity_source not in {"app_label", "compose", "manual", "container_metadata"}:
            raise NavigationIdentityError("invalid_identity_source", "Unsupported identity source", 422)
        with self._lock, self._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            card = conn.execute(
                "SELECT card_id,node_id,container_id,card_type FROM navigation_cards WHERE card_id=?",
                (card_id,),
            ).fetchone()
            if card is None:
                raise NavigationIdentityError("card_not_found", "Navigation card was not found", 404)
            if card["card_type"] != "container" or not card["container_id"]:
                raise NavigationIdentityError("container_card_required", "Only a container navigation card can have a Docker identity", 422)
            current_id = _valid_container_id(card["container_id"])
            if expected_container_id and current_id != _valid_container_id(expected_container_id):
                raise NavigationIdentityError("container_binding_conflict", "The card is no longer bound to the expected container", 409)
            by_card = conn.execute("SELECT * FROM navigation_container_identities WHERE card_id=?", (card_id,)).fetchone()
            by_key = conn.execute(
                "SELECT * FROM navigation_container_identities WHERE node_id=? AND identity_key=?",
                (card["node_id"], key),
            ).fetchone()
            if by_card and by_card["identity_key"] != key:
                raise NavigationIdentityError("identity_key_conflict", "This card is already bound to a different stable identity", 409)
            if by_key and by_key["card_id"] != card_id:
                raise NavigationIdentityError("identity_already_bound", "This stable identity is already bound to another navigation card", 409)
            now = _now()
            if by_card:
                conn.execute(
                    "UPDATE navigation_container_identities SET current_container_id=?,identity_source=?,project_name=?,service_name=?,container_name=?,fingerprint_json=?,updated_at=? WHERE card_id=?",
                    (current_id, identity_source, project_name, service_name, container_name, _encode_fingerprint(fingerprint), now, card_id),
                )
            else:
                conn.execute(
                    """INSERT INTO navigation_container_identities(
                        identity_id,node_id,identity_key,identity_source,card_id,current_container_id,
                        project_name,service_name,container_name,fingerprint_json,created_at,updated_at
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (str(uuid.uuid4()), card["node_id"], key, identity_source, card_id, current_id,
                     project_name, service_name, container_name, _encode_fingerprint(fingerprint), now, now),
                )
            conn.commit()
        return self.get_by_card(card_id) or {}

    def update_fingerprint(self, card_id: str, fingerprint: dict[str, Any], *, container_name: str | None = None) -> None:
        with self._lock, self._connection() as conn:
            conn.execute(
                "UPDATE navigation_container_identities SET fingerprint_json=?,container_name=COALESCE(?,container_name),updated_at=? WHERE card_id=?",
                (_encode_fingerprint(fingerprint), container_name, _now(), card_id),
            )
            conn.commit()

    def get_by_card(self, card_id: str) -> dict[str, Any] | None:
        with self._lock, self._connection() as conn:
            row = conn.execute("SELECT * FROM navigation_container_identities WHERE card_id=?", (card_id,)).fetchone()
        return self._decode(row) if row else None

    def get_by_identity(self, node_id: str, identity_key: str) -> dict[str, Any] | None:
        key = _valid_identity_key(identity_key)
        with self._lock, self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM navigation_container_identities WHERE node_id=? AND identity_key=?",
                (node_id, key),
            ).fetchone()
        return self._decode(row) if row else None

    def rebind_container(
        self,
        card_id: str,
        expected_old_container_id: str,
        new_container_id: str,
        *,
        identity_key: str | None = None,
        identity_source: str | None = None,
        reason: str = "confirmed_rebind",
        project_name: str | None = None,
        service_name: str | None = None,
        container_name: str | None = None,
        fingerprint: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        old_id = _valid_container_id(expected_old_container_id)
        new_id = _valid_container_id(new_container_id)
        if old_id == new_id:
            return {"status": "unchanged", "card_id": card_id, "container_id": new_id}
        key = _valid_identity_key(identity_key) if identity_key else None
        source = identity_source or "manual"
        if source not in {"app_label", "compose", "manual", "container_metadata"}:
            raise NavigationIdentityError("invalid_identity_source", "Unsupported identity source", 422)
        with self._lock, self._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            card = conn.execute(
                "SELECT card_id,node_id,container_id,card_type,updated_at FROM navigation_cards WHERE card_id=?",
                (card_id,),
            ).fetchone()
            if card is None:
                raise NavigationIdentityError("card_not_found", "Navigation card was not found", 404)
            if card["card_type"] != "container":
                raise NavigationIdentityError("container_card_required", "Only container navigation cards can be rebound", 422)
            current_id = _valid_container_id(card["container_id"])
            if current_id == new_id:
                conn.commit()
                return {"status": "unchanged", "card_id": card_id, "container_id": new_id}
            if current_id != old_id:
                raise NavigationIdentityError("container_binding_conflict", "The card changed since the update began; refresh before rebinding", 409)
            duplicate = conn.execute(
                "SELECT card_id FROM navigation_cards WHERE node_id=? AND card_type='container' AND container_id=? AND card_id<>?",
                (card["node_id"], new_id, card_id),
            ).fetchone()
            if duplicate:
                raise NavigationIdentityError("new_container_already_bound", "The new container is already linked to another navigation card", 409)
            mapping = conn.execute("SELECT * FROM navigation_container_identities WHERE card_id=?", (card_id,)).fetchone()
            if mapping and mapping["current_container_id"] != old_id:
                raise NavigationIdentityError("identity_binding_conflict", "The saved stable identity no longer points to the expected old container", 409)
            if mapping and key and mapping["identity_key"] != key:
                raise NavigationIdentityError("identity_key_conflict", "The replacement container has a different stable identity", 409)
            effective_key = mapping["identity_key"] if mapping else key
            if effective_key:
                other = conn.execute(
                    "SELECT card_id FROM navigation_container_identities WHERE node_id=? AND identity_key=? AND card_id<>?",
                    (card["node_id"], effective_key, card_id),
                ).fetchone()
                if other:
                    raise NavigationIdentityError("identity_already_bound", "This stable identity is already bound to another navigation card", 409)
            now = _now()
            updated_at = max(now, int(card["updated_at"] or 0) + 1)
            # Only container_id and updated_at change. card_id, URLs, Lucky mapping,
            # title, group, icon, lock flags, layout and settings remain untouched.
            conn.execute(
                "UPDATE navigation_cards SET container_id=?,updated_at=? WHERE card_id=? AND container_id=?",
                (new_id, updated_at, card_id, old_id),
            )
            if mapping:
                conn.execute(
                    "UPDATE navigation_container_identities SET current_container_id=?,project_name=COALESCE(?,project_name),service_name=COALESCE(?,service_name),container_name=COALESCE(?,container_name),fingerprint_json=?,updated_at=? WHERE card_id=?",
                    (new_id, project_name, service_name, container_name, _encode_fingerprint(fingerprint), updated_at, card_id),
                )
                identity_id = mapping["identity_id"]
                identity_source_value = mapping["identity_source"]
            elif effective_key:
                identity_id = str(uuid.uuid4())
                identity_source_value = source
                conn.execute(
                    """INSERT INTO navigation_container_identities(
                        identity_id,node_id,identity_key,identity_source,card_id,current_container_id,
                        project_name,service_name,container_name,fingerprint_json,created_at,updated_at
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (identity_id, card["node_id"], effective_key, source, card_id, new_id,
                     project_name, service_name, container_name, _encode_fingerprint(fingerprint), updated_at, updated_at),
                )
            else:
                identity_id = None
                identity_source_value = None
            conn.execute(
                """INSERT INTO navigation_container_identity_history(
                    identity_id,node_id,card_id,identity_key,old_container_id,new_container_id,reason,created_at
                ) VALUES(?,?,?,?,?,?,?,?)""",
                (identity_id, card["node_id"], card_id, effective_key, old_id, new_id, str(reason)[:80], updated_at),
            )
            conn.commit()
        return {
            "status": "rebound", "card_id": card_id, "old_container_id": old_id,
            "new_container_id": new_id, "identity_key": effective_key,
            "identity_source": identity_source_value,
            "preserved_navigation_card": True,
            "preserved_lucky_mapping": True,
        }

    def list_bindings(self, limit: int = 200) -> list[dict[str, Any]]:
        bounded = max(1, min(int(limit), 500))
        with self._lock, self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM navigation_container_identities ORDER BY updated_at DESC LIMIT ?",
                (bounded,),
            ).fetchall()
        return [self._decode(row) for row in rows]

    def list_history(self, card_id: str, limit: int = 100) -> list[dict[str, Any]]:
        bounded = max(1, min(int(limit), 200))
        with self._lock, self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM navigation_container_identity_history WHERE card_id=? ORDER BY created_at DESC,history_id DESC LIMIT ?",
                (card_id, bounded),
            ).fetchall()
        return [dict(row) for row in rows]
