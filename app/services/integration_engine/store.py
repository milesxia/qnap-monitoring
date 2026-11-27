from __future__ import annotations

import json
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

from app.services.integration_engine.security import SecretBox
from app.services.integration_engine.http import IntegrationError, safe_json


class IntegrationStore:
    def __init__(self, data_dir: str | Path):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "integrations.db"
        self.secrets = SecretBox(self.data_dir)
        self.initialize()

    def connect(self):
        db = sqlite3.connect(self.db_path, timeout=20)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=20000")
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def initialize(self):
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
            CREATE TABLE IF NOT EXISTS integration_instances (
                instance_id TEXT PRIMARY KEY,
                provider_id TEXT NOT NULL,
                name TEXT NOT NULL,
                base_url TEXT NOT NULL DEFAULT '',
                credentials_encrypted TEXT NOT NULL DEFAULT '',
                settings_json TEXT NOT NULL DEFAULT '{}',
                enabled INTEGER NOT NULL DEFAULT 1,
                poll_interval INTEGER NOT NULL DEFAULT 60,
                poll_when_hidden INTEGER NOT NULL DEFAULT 0,
                visible_until INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_integration_instances_provider
                ON integration_instances(provider_id, enabled);
            CREATE TABLE IF NOT EXISTS integration_snapshots (
                instance_id TEXT PRIMARY KEY,
                state TEXT NOT NULL DEFAULT 'unknown',
                last_attempt_at INTEGER NOT NULL DEFAULT 0,
                last_success_at INTEGER NOT NULL DEFAULT 0,
                last_error_code TEXT,
                latency_ms INTEGER NOT NULL DEFAULT 0,
                snapshot_json TEXT NOT NULL DEFAULT '{}',
                updated_at INTEGER NOT NULL,
                FOREIGN KEY(instance_id) REFERENCES integration_instances(instance_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS integration_visibility (
                instance_id TEXT NOT NULL,
                viewer_key TEXT NOT NULL,
                visible_until INTEGER NOT NULL,
                PRIMARY KEY(instance_id, viewer_key),
                FOREIGN KEY(instance_id) REFERENCES integration_instances(instance_id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_integration_visibility_until
                ON integration_visibility(visible_until);
            CREATE TABLE IF NOT EXISTS integration_events (
                event_id TEXT PRIMARY KEY,
                instance_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_integration_events_created
                ON integration_events(created_at);
            """)
            db.execute("PRAGMA user_version=1")

    def create_instance(self, provider_id: str, name: str, base_url: str, credentials: dict[str, Any],
                        settings: dict[str, Any], enabled: bool, poll_interval: int, poll_when_hidden: bool,
                        instance_id: str | None = None) -> str:
        now = int(time.time())
        instance_id = instance_id or str(uuid.uuid4())
        encrypted = self.secrets.encrypt(credentials or {})
        with self.connect() as db:
            db.execute("""INSERT INTO integration_instances(
                instance_id,provider_id,name,base_url,credentials_encrypted,settings_json,enabled,
                poll_interval,poll_when_hidden,created_at,updated_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""", (
                instance_id, provider_id, name, base_url, encrypted,
                json.dumps(settings or {}, ensure_ascii=False, separators=(",", ":")),
                int(enabled), int(poll_interval), int(poll_when_hidden), now, now,
            ))
            db.execute("INSERT INTO integration_snapshots(instance_id,updated_at) VALUES(?,?)", (instance_id, now))
        return instance_id

    def update_instance(self, instance_id: str, *, name: str, base_url: str, credentials: dict[str, Any] | None,
                        settings: dict[str, Any], enabled: bool, poll_interval: int, poll_when_hidden: bool) -> bool:
        now = int(time.time())
        with self.connect() as db:
            row = db.execute("SELECT credentials_encrypted FROM integration_instances WHERE instance_id=?", (instance_id,)).fetchone()
            if not row:
                return False
            encrypted = row[0] if credentials is None else self.secrets.encrypt(credentials)
            db.execute("""UPDATE integration_instances SET name=?,base_url=?,credentials_encrypted=?,settings_json=?,
                enabled=?,poll_interval=?,poll_when_hidden=?,updated_at=? WHERE instance_id=?""", (
                name, base_url, encrypted, json.dumps(settings or {}, ensure_ascii=False, separators=(",", ":")),
                int(enabled), int(poll_interval), int(poll_when_hidden), now, instance_id,
            ))
        return True

    def delete_instance(self, instance_id: str) -> bool:
        with self.connect() as db:
            cur = db.execute("DELETE FROM integration_instances WHERE instance_id=?", (instance_id,))
            return cur.rowcount > 0

    def get_instance(self, instance_id: str, include_secret: bool = False) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM integration_instances WHERE instance_id=?", (instance_id,)).fetchone()
        if not row:
            return None
        result = dict(row)
        try:
            settings = json.loads(result.pop("settings_json") or "{}")
            result["settings"] = settings if include_secret else safe_json(settings)
        except json.JSONDecodeError:
            result["settings"] = {}
        encrypted = result.pop("credentials_encrypted", "")
        try:
            credentials = self.secrets.decrypt(encrypted) if encrypted else {}
        except RuntimeError:
            if include_secret:
                raise
            credentials = {}
            result["credential_error"] = "integration_secret_unavailable"
        if include_secret:
            result["credentials"] = credentials
        else:
            result["credentials_configured"] = bool(credentials) or bool(result.get("credential_error"))
            result["credential_fields"] = sorted(credentials.keys())
        result["enabled"] = bool(result["enabled"])
        result["poll_when_hidden"] = bool(result["poll_when_hidden"])
        return result

    def list_instances(self, enabled_only: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT instance_id FROM integration_instances"
        if enabled_only:
            sql += " WHERE enabled=1"
        sql += " ORDER BY provider_id,name"
        with self.connect() as db:
            rows = db.execute(sql).fetchall()
        return [item for row in rows if (item := self.get_instance(row[0])) is not None]

    def get_runtime_instance(self, instance_id: str) -> dict[str, Any] | None:
        return self.get_instance(instance_id, include_secret=True)

    def mark_visible(self, instance_id: str, viewer_key: str, visible: bool, ttl_seconds: int = 90) -> bool:
        now = int(time.time())
        until = now + max(15, min(int(ttl_seconds), 300))
        with self.connect() as db:
            exists = db.execute("SELECT 1 FROM integration_instances WHERE instance_id=?", (instance_id,)).fetchone()
            if not exists:
                return False
            if visible:
                db.execute("""INSERT INTO integration_visibility(instance_id,viewer_key,visible_until) VALUES(?,?,?)
                    ON CONFLICT(instance_id,viewer_key) DO UPDATE SET visible_until=excluded.visible_until""",
                    (instance_id, viewer_key, until))
            else:
                db.execute("DELETE FROM integration_visibility WHERE instance_id=? AND viewer_key=?", (instance_id, viewer_key))
            db.execute("DELETE FROM integration_visibility WHERE visible_until<?", (now,))
            return True

    def has_visible_viewer(self, instance_id: str, now: int | None = None) -> bool:
        now = int(now or time.time())
        with self.connect() as db:
            db.execute("DELETE FROM integration_visibility WHERE visible_until<?", (now,))
            row = db.execute("SELECT 1 FROM integration_visibility WHERE instance_id=? AND visible_until>=? LIMIT 1",
                             (instance_id, now)).fetchone()
        return row is not None

    def save_snapshot(self, instance_id: str, state: str, snapshot: dict[str, Any], latency_ms: int,
                      error_code: str | None = None) -> None:
        now = int(time.time())
        encoded = json.dumps(safe_json(snapshot or {}), ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        if len(encoded.encode("utf-8")) > 1_000_000:
            raise IntegrationError("snapshot_too_large", "Collected snapshot exceeded the storage size limit")
        with self.connect() as db:
            row = db.execute("SELECT last_success_at FROM integration_snapshots WHERE instance_id=?", (instance_id,)).fetchone()
            if not row:
                return
            last_success = now if state in {"online", "degraded"} else int(row[0] or 0)
            db.execute("""UPDATE integration_snapshots SET state=?,last_attempt_at=?,last_success_at=?,
                last_error_code=?,latency_ms=?,snapshot_json=?,updated_at=? WHERE instance_id=?""", (
                state, now, last_success, error_code, max(0, int(latency_ms)),
                encoded, now, instance_id,
            ))

    def get_snapshot(self, instance_id: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM integration_snapshots WHERE instance_id=?", (instance_id,)).fetchone()
        if not row:
            return None
        result = dict(row)
        try:
            result["snapshot"] = json.loads(result.pop("snapshot_json") or "{}")
        except json.JSONDecodeError:
            result["snapshot"] = {}
        return result

    def add_event(self, instance_id: str, event_type: str, payload: dict[str, Any]) -> None:
        now = int(time.time())
        safe_payload = safe_json(payload or {})
        encoded = json.dumps(safe_payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        size = len(encoded.encode("utf-8"))
        if size > 12000:
            # Keep a valid, explicit summary instead of truncating serialized JSON.
            summary = {key: str(safe_payload[key])[:256] for key in
                       ("instance_id", "provider_id", "name", "action", "status", "error_code", "reason")
                       if key in safe_payload}
            encoded = json.dumps({"payload_truncated": True, "original_bytes": size, "summary": summary},
                                 ensure_ascii=False, separators=(",", ":"))
        with self.connect() as db:
            db.execute("INSERT INTO integration_events(event_id,instance_id,event_type,payload_json,created_at) VALUES(?,?,?,?,?)", (
                str(uuid.uuid4()), instance_id, event_type,
                encoded, now,
            ))
            db.execute("DELETE FROM integration_events WHERE created_at<?", (now - 90 * 86400,))

    def summary(self) -> dict[str, Any]:
        with self.connect() as db:
            rows = db.execute("""SELECT i.provider_id,i.enabled,s.state FROM integration_instances i
                LEFT JOIN integration_snapshots s ON s.instance_id=i.instance_id""").fetchall()
        enabled = [row for row in rows if row["enabled"]]
        counts: dict[str, int] = {}
        for row in enabled:
            state = row["state"] or "unknown"
            counts[state] = counts.get(state, 0) + 1
        return {"total": len(rows), "enabled": len(enabled), "states": counts,
                "online": counts.get("online", 0), "offline": counts.get("offline", 0),
                "unknown": counts.get("unknown", 0)}
