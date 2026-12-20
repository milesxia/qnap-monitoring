from __future__ import annotations

import json
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import re


def _quiet_until(now: int, quiet_start: str | None, quiet_end: str | None, timezone: str) -> int:
    if not quiet_start or not quiet_end:
        return now
    try:
        start_h, start_m = (int(x) for x in quiet_start.split(":"))
        end_h, end_m = (int(x) for x in quiet_end.split(":"))
        if not (0 <= start_h <= 23 and 0 <= start_m <= 59 and 0 <= end_h <= 23 and 0 <= end_m <= 59):
            return now
        tz = ZoneInfo(timezone)
        current = datetime.fromtimestamp(now, tz)
        start = current.replace(hour=start_h, minute=start_m, second=0, microsecond=0)
        end = current.replace(hour=end_h, minute=end_m, second=0, microsecond=0)
        if end <= start:
            if current >= start:
                end += timedelta(days=1)
                active = True
            else:
                start -= timedelta(days=1)
                active = current < end
        else:
            active = start <= current < end
        return int(end.timestamp()) if active else now
    except (ValueError, ZoneInfoNotFoundError):
        return now


CHANNEL_KINDS = ("telegram", "wecom", "dingtalk", "feishu", "email", "wecom_app")

CHANNEL_TABLE = """CREATE TABLE IF NOT EXISTS notification_channels (
    channel_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK(kind IN (%s)),
    name TEXT NOT NULL,
    config_encrypted TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
)""" % ",".join("'%s'" % kind for kind in CHANNEL_KINDS)


class NotificationStore:
    """Additive notification tables stored in the existing application SQLite DB."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    def connect(self):
        db = sqlite3.connect(self.db_path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=15000")
        return db

    def initialize(self):
        with self.connect() as db:
            db.execute(CHANNEL_TABLE)
            current = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='notification_channels'").fetchone()[0]
            if any(f"'{kind}'" not in current for kind in CHANNEL_KINDS):
                # SQLite cannot change a CHECK constraint in place: rebuild the table
                # in one transaction so a failure leaves the old table untouched.
                db.executescript(f"""
                BEGIN;
                ALTER TABLE notification_channels RENAME TO notification_channels_old;
                {CHANNEL_TABLE};
                INSERT INTO notification_channels(channel_id,kind,name,config_encrypted,enabled,created_at,updated_at)
                  SELECT channel_id,kind,name,config_encrypted,enabled,created_at,updated_at FROM notification_channels_old;
                DROP TABLE notification_channels_old;
                COMMIT;
                """)
            db.executescript("""
            CREATE TABLE IF NOT EXISTS notification_rules (
                rule_id TEXT PRIMARY KEY,
                event_type TEXT NOT NULL,
                channel_ids_json TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                cooldown_seconds INTEGER NOT NULL DEFAULT 300,
                quiet_start TEXT,
                quiet_end TEXT,
                timezone TEXT NOT NULL DEFAULT 'Asia/Shanghai',
                updated_at INTEGER NOT NULL,
                UNIQUE(event_type)
            );
            CREATE TABLE IF NOT EXISTS notification_deliveries (
                delivery_id TEXT PRIMARY KEY,
                rule_id TEXT,
                event_id TEXT NOT NULL,
                channel_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                status TEXT NOT NULL,
                attempt_count INTEGER NOT NULL DEFAULT 0,
                error_code TEXT,
                created_at INTEGER NOT NULL,
                delivered_at INTEGER,
                next_attempt_at INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_notification_delivery_due
              ON notification_deliveries(status, next_attempt_at, created_at);
            CREATE INDEX IF NOT EXISTS idx_notification_delivery_event
              ON notification_deliveries(event_id);
            """)
            rule_columns = {r[1] for r in db.execute("PRAGMA table_info(notification_rules)")}
            for name, declaration in {
                "cooldown_seconds": "INTEGER NOT NULL DEFAULT 300",
                "quiet_start": "TEXT",
                "quiet_end": "TEXT",
                "timezone": "TEXT NOT NULL DEFAULT 'Asia/Shanghai'",
            }.items():
                if name not in rule_columns:
                    db.execute(f"ALTER TABLE notification_rules ADD COLUMN {name} {declaration}")
            columns = {r[1] for r in db.execute("PRAGMA table_info(notification_deliveries)")}
            if "sending_at" not in columns:
                db.execute("ALTER TABLE notification_deliveries ADD COLUMN sending_at INTEGER NOT NULL DEFAULT 0")

    def list_channels(self):
        with self.connect() as db:
            rows = db.execute("SELECT channel_id,kind,name,enabled,created_at,updated_at FROM notification_channels ORDER BY created_at").fetchall()
        return [dict(r) for r in rows]

    def save_channel(self, channel_id: str, kind: str, name: str, encrypted: str, enabled: bool):
        now = int(time.time())
        with self.connect() as db:
            db.execute("""INSERT INTO notification_channels(channel_id,kind,name,config_encrypted,enabled,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?) ON CONFLICT(channel_id) DO UPDATE SET kind=excluded.kind,name=excluded.name,
                config_encrypted=excluded.config_encrypted,enabled=excluded.enabled,updated_at=excluded.updated_at""",
                (channel_id, kind, name, encrypted, int(enabled), now, now))
        return channel_id

    def channel_secret(self, channel_id: str):
        with self.connect() as db:
            row = db.execute("SELECT config_encrypted FROM notification_channels WHERE channel_id=?", (channel_id,)).fetchone()
        return row[0] if row else None

    def delete_channel(self, channel_id: str):
        with self.connect() as db:
            db.execute("DELETE FROM notification_channels WHERE channel_id=?", (channel_id,))
            rows = db.execute("SELECT rule_id,channel_ids_json FROM notification_rules").fetchall()
            for row in rows:
                ids = [x for x in json.loads(row[1]) if x != channel_id]
                db.execute("UPDATE notification_rules SET channel_ids_json=?,updated_at=? WHERE rule_id=?",
                           (json.dumps(ids), int(time.time()), row[0]))

    def list_rules(self):
        with self.connect() as db:
            rows = db.execute("SELECT rule_id,event_type,channel_ids_json,enabled,cooldown_seconds,quiet_start,quiet_end,timezone,updated_at FROM notification_rules ORDER BY event_type").fetchall()
        return [{"rule_id":r[0],"event_type":r[1],"channel_ids":json.loads(r[2]),"enabled":bool(r[3]),"cooldown_seconds":r[4],"quiet_start":r[5],"quiet_end":r[6],"timezone":r[7],"updated_at":r[8]} for r in rows]

    def replace_rules(self, rules: list[dict[str, Any]]):
        now = int(time.time())
        with self.connect() as db:
            known = {r[0] for r in db.execute("SELECT channel_id FROM notification_channels")}
            for rule in rules:
                channel_ids = list(dict.fromkeys(rule["channel_ids"]))
                if not set(channel_ids).issubset(known):
                    raise ValueError("unknown_channel")
                rule_id = rule.get("rule_id") or str(uuid.uuid4())
                cooldown = max(0, min(int(rule.get("cooldown_seconds", 300)), 86400))
                quiet_start = rule.get("quiet_start") or None
                quiet_end = rule.get("quiet_end") or None
                timezone = rule.get("timezone") or "Asia/Shanghai"
                if bool(quiet_start) != bool(quiet_end):
                    raise ValueError("quiet_window_requires_start_and_end")
                if quiet_start and (not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", quiet_start) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", quiet_end)):
                    raise ValueError("invalid_quiet_window")
                try:
                    ZoneInfo(timezone)
                except ZoneInfoNotFoundError:
                    raise ValueError("invalid_timezone")
                db.execute("""INSERT INTO notification_rules(rule_id,event_type,channel_ids_json,enabled,cooldown_seconds,quiet_start,quiet_end,timezone,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(event_type) DO UPDATE SET channel_ids_json=excluded.channel_ids_json,
                    enabled=excluded.enabled,cooldown_seconds=excluded.cooldown_seconds,quiet_start=excluded.quiet_start,
                    quiet_end=excluded.quiet_end,timezone=excluded.timezone,updated_at=excluded.updated_at""",
                    (rule_id, rule["event_type"], json.dumps(channel_ids), int(rule.get("enabled", True)), cooldown, quiet_start, quiet_end, timezone, now))

    def enqueue_event(self, event_type: str, payload: dict[str, Any]):
        event_id = str(uuid.uuid4())
        now = int(time.time())
        safe_payload = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))[:12000]
        with self.connect() as db:
            rules = db.execute("SELECT rule_id,channel_ids_json,cooldown_seconds,quiet_start,quiet_end,timezone FROM notification_rules WHERE event_type=? AND enabled=1", (event_type,)).fetchall()
            for rule in rules:
                quiet_until = _quiet_until(now, rule[3], rule[4], rule[5])
                for channel_id in json.loads(rule[1]):
                    exists = db.execute("SELECT 1 FROM notification_channels WHERE channel_id=? AND enabled=1", (channel_id,)).fetchone()
                    if not exists:
                        continue
                    recent = db.execute("SELECT 1 FROM notification_deliveries WHERE event_type=? AND channel_id=? AND created_at>=? LIMIT 1",
                                        (event_type, channel_id, now - int(rule[2]))).fetchone() if int(rule[2]) else None
                    if recent:
                        continue
                    db.execute("""INSERT INTO notification_deliveries(delivery_id,rule_id,event_id,channel_id,event_type,payload_json,status,created_at,next_attempt_at)
                        VALUES(?,?,?,?,?,?,'pending',?,?)""",
                        (str(uuid.uuid4()), rule[0], event_id, channel_id, event_type, safe_payload, now, max(now, quiet_until)))
        return event_id

    def claim_due_deliveries(self, limit: int = 20):
        now = int(time.time())
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE notification_deliveries SET status='retry',sending_at=0,next_attempt_at=? WHERE status='sending' AND sending_at<?", (now, now - 120))
            rows = db.execute("""SELECT d.delivery_id FROM notification_deliveries d
                JOIN notification_channels c ON c.channel_id=d.channel_id
                WHERE d.status IN ('pending','retry') AND d.next_attempt_at<=? AND c.enabled=1
                ORDER BY d.created_at LIMIT ?""", (now, max(1,min(limit,100)))).fetchall()
            ids = [r[0] for r in rows]
            for delivery_id in ids:
                db.execute("UPDATE notification_deliveries SET status='sending',sending_at=? WHERE delivery_id=? AND status IN ('pending','retry')", (now, delivery_id))
            if not ids:
                return []
            placeholders = ",".join("?" for _ in ids)
            claimed = db.execute(f"""SELECT d.*,c.kind,c.config_encrypted FROM notification_deliveries d
                JOIN notification_channels c ON c.channel_id=d.channel_id WHERE d.delivery_id IN ({placeholders}) AND d.status='sending'""", ids).fetchall()
        return [dict(r) for r in claimed]

    def mark_delivery(self, delivery_id: str, success: bool, error_code: str | None = None, retry_at: int | None = None):
        now = int(time.time())
        with self.connect() as db:
            row = db.execute("SELECT attempt_count FROM notification_deliveries WHERE delivery_id=?", (delivery_id,)).fetchone()
            if not row:
                return
            attempts = int(row[0]) + 1
            if success:
                db.execute("UPDATE notification_deliveries SET status='delivered',attempt_count=?,error_code=NULL,delivered_at=?,next_attempt_at=0,sending_at=0 WHERE delivery_id=?",
                           (attempts, now, delivery_id))
            elif attempts >= 4 or retry_at is None:
                db.execute("UPDATE notification_deliveries SET status='failed',attempt_count=?,error_code=?,next_attempt_at=0,sending_at=0 WHERE delivery_id=?",
                           (attempts, error_code or "delivery_failed", delivery_id))
            else:
                db.execute("UPDATE notification_deliveries SET status='retry',attempt_count=?,error_code=?,next_attempt_at=?,sending_at=0 WHERE delivery_id=?",
                           (attempts, error_code or "delivery_failed", retry_at, delivery_id))

    def deliveries(self, limit: int = 100):
        with self.connect() as db:
            rows = db.execute("""SELECT delivery_id,event_id,channel_id,event_type,status,attempt_count,error_code,created_at,delivered_at
                FROM notification_deliveries ORDER BY created_at DESC LIMIT ?""", (max(1,min(limit,500)),)).fetchall()
        return [dict(r) for r in rows]
