from __future__ import annotations

import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from app.storage.migration_backup import created_this_run


class AutomationScheduleError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class AutomationScheduleStore:
    """Additive SQLite store for scheduled operations and their dispatch history."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=20)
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
            yield conn
        finally:
            conn.close()

    def _backup_before_migration(self) -> None:
        if created_this_run(self.path):
            return
        if not self.path.exists() or self.path.stat().st_size == 0:
            return
        stamp = int(time.time())
        backup = self.path.with_name(f"{self.path.name}.pre-t06-1-scheduler-{stamp}.bak")
        suffix = 0
        while backup.exists():
            suffix += 1
            backup = self.path.with_name(f"{self.path.name}.pre-t06-1-scheduler-{stamp}-{suffix}.bak")
        source = sqlite3.connect(self.path, timeout=20)
        target = sqlite3.connect(backup)
        try:
            source.backup(target)
            target.commit()
        finally:
            target.close()
            source.close()

    def initialize(self) -> None:
        existed = self.path.exists() and self.path.stat().st_size > 0
        with self._connection() as conn:
            row = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='automation_schedule_schema_version'"
            ).fetchone()
        if row is None and existed:
            self._backup_before_migration()
        with self._connection() as conn:
            conn.executescript(
                """
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS automation_schedule_schema_version (
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                    version INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS automation_schedules (
                    schedule_id TEXT PRIMARY KEY,
                    node_id TEXT NOT NULL DEFAULT 'local',
                    name TEXT NOT NULL,
                    schedule_type TEXT NOT NULL CHECK(schedule_type IN ('daily','weekly','every_n_days')),
                    schedule_json TEXT NOT NULL,
                    timezone TEXT NOT NULL,
                    target_json TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
                    missed_policy TEXT NOT NULL DEFAULT 'skip' CHECK(missed_policy IN ('skip','run_once')),
                    stagger_seconds INTEGER NOT NULL DEFAULT 0,
                    readiness_delay_seconds INTEGER NOT NULL DEFAULT 0,
                    readiness_timeout_seconds INTEGER NOT NULL DEFAULT 120,
                    next_run_at INTEGER NOT NULL,
                    last_run_at INTEGER,
                    last_status TEXT NOT NULL DEFAULT 'never',
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_automation_schedules_due
                    ON automation_schedules(enabled, next_run_at);
                CREATE TABLE IF NOT EXISTS automation_schedule_runs (
                    run_id TEXT PRIMARY KEY,
                    schedule_id TEXT NOT NULL,
                    scheduled_for INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    task_ids_json TEXT NOT NULL DEFAULT '[]',
                    error_code TEXT,
                    detail_json TEXT NOT NULL DEFAULT '{}',
                    created_at INTEGER NOT NULL,
                    finished_at INTEGER,
                    UNIQUE(schedule_id, scheduled_for)
                );
                CREATE INDEX IF NOT EXISTS idx_automation_schedule_runs_history
                    ON automation_schedule_runs(schedule_id, created_at DESC);
                CREATE TABLE IF NOT EXISTS automation_scheduler_lease (
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                    owner_id TEXT NOT NULL,
                    lease_until INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                INSERT INTO automation_schedule_schema_version(singleton,version,updated_at)
                VALUES(1,1,strftime('%s','now'))
                ON CONFLICT(singleton) DO UPDATE SET
                    version=MAX(automation_schedule_schema_version.version,1),
                    updated_at=excluded.updated_at;
                COMMIT;
                """
            )

    @staticmethod
    def _decode(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        for key in ("schedule_json", "target_json"):
            try:
                item[key.removesuffix("_json")] = json.loads(item.pop(key))
            except (TypeError, json.JSONDecodeError):
                item[key.removesuffix("_json")] = {}
        item["enabled"] = bool(item.get("enabled"))
        return item

    @staticmethod
    def _json(value: Any) -> str:
        try:
            encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        except (TypeError, ValueError) as exc:
            raise AutomationScheduleError("invalid_schedule_payload", "Schedule data must be valid JSON", 422) from exc
        if len(encoded.encode("utf-8")) > 32768:
            raise AutomationScheduleError("schedule_payload_too_large", "Schedule data exceeds 32 KiB", 413)
        return encoded

    def create(self, data: dict[str, Any]) -> dict[str, Any]:
        now = int(time.time())
        schedule_id = str(uuid.uuid4())
        with self._connection() as conn:
            conn.execute(
                """INSERT INTO automation_schedules(
                    schedule_id,node_id,name,schedule_type,schedule_json,timezone,target_json,enabled,
                    missed_policy,stagger_seconds,readiness_delay_seconds,readiness_timeout_seconds,
                    next_run_at,created_at,updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    schedule_id, data.get("node_id", "local"), data["name"], data["schedule_type"],
                    self._json(data["schedule"]), data["timezone"], self._json(data["target"]),
                    1 if data.get("enabled", True) else 0, data.get("missed_policy", "skip"),
                    int(data.get("stagger_seconds", 0)), int(data.get("readiness_delay_seconds", 0)),
                    int(data.get("readiness_timeout_seconds", 120)), int(data["next_run_at"]), now, now,
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM automation_schedules WHERE schedule_id=?", (schedule_id,)).fetchone()
        return self._decode(row)

    def get(self, schedule_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM automation_schedules WHERE schedule_id=?", (schedule_id,)).fetchone()
        return self._decode(row) if row else None

    def list(self, include_disabled: bool = True) -> list[dict[str, Any]]:
        query = "SELECT * FROM automation_schedules"
        params: tuple[Any, ...] = ()
        if not include_disabled:
            query += " WHERE enabled=1"
        query += " ORDER BY created_at DESC"
        with self._connection() as conn:
            rows = conn.execute(query, params).fetchall()
        return [self._decode(row) for row in rows]

    def update(self, schedule_id: str, data: dict[str, Any]) -> dict[str, Any]:
        current = self.get(schedule_id)
        if current is None:
            raise AutomationScheduleError("schedule_not_found", "Schedule was not found", 404)
        fields = {
            "name": data.get("name", current["name"]),
            "schedule_type": data.get("schedule_type", current["schedule_type"]),
            "schedule_json": self._json(data.get("schedule", current["schedule"])),
            "timezone": data.get("timezone", current["timezone"]),
            "target_json": self._json(data.get("target", current["target"])),
            "enabled": 1 if data.get("enabled", current["enabled"]) else 0,
            "missed_policy": data.get("missed_policy", current["missed_policy"]),
            "stagger_seconds": int(data.get("stagger_seconds", current["stagger_seconds"])),
            "readiness_delay_seconds": int(data.get("readiness_delay_seconds", current["readiness_delay_seconds"])),
            "readiness_timeout_seconds": int(data.get("readiness_timeout_seconds", current["readiness_timeout_seconds"])),
            "next_run_at": int(data.get("next_run_at", current["next_run_at"])),
            "updated_at": int(time.time()),
        }
        with self._connection() as conn:
            conn.execute(
                """UPDATE automation_schedules SET name=?,schedule_type=?,schedule_json=?,timezone=?,target_json=?,
                    enabled=?,missed_policy=?,stagger_seconds=?,readiness_delay_seconds=?,readiness_timeout_seconds=?,
                    next_run_at=?,updated_at=? WHERE schedule_id=?""",
                (*fields.values(), schedule_id),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM automation_schedules WHERE schedule_id=?", (schedule_id,)).fetchone()
        return self._decode(row)

    def delete(self, schedule_id: str) -> bool:
        with self._connection() as conn:
            cur = conn.execute("DELETE FROM automation_schedules WHERE schedule_id=?", (schedule_id,))
            conn.commit()
        return cur.rowcount > 0

    def claim_due(self, owner_id: str, now: int, lease_seconds: int, next_run_fn) -> list[dict[str, Any]]:
        """Acquire a single-instance lease and atomically advance due schedules."""
        claimed: list[dict[str, Any]] = []
        with self._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            lease = conn.execute("SELECT owner_id,lease_until FROM automation_scheduler_lease WHERE singleton=1").fetchone()
            if lease and int(lease["lease_until"]) > now and lease["owner_id"] != owner_id:
                conn.rollback()
                return []
            conn.execute(
                """INSERT INTO automation_scheduler_lease(singleton,owner_id,lease_until,updated_at)
                   VALUES(1,?,?,?) ON CONFLICT(singleton) DO UPDATE SET
                   owner_id=excluded.owner_id,lease_until=excluded.lease_until,updated_at=excluded.updated_at""",
                (owner_id, now + lease_seconds, now),
            )
            rows = conn.execute(
                "SELECT * FROM automation_schedules WHERE enabled=1 AND next_run_at<=? ORDER BY next_run_at LIMIT 50",
                (now,),
            ).fetchall()
            for row in rows:
                item = self._decode(row)
                scheduled_for = int(row["next_run_at"])
                run_id = str(uuid.uuid4())
                next_run = int(next_run_fn(item, now))
                try:
                    conn.execute(
                        "INSERT INTO automation_schedule_runs(run_id,schedule_id,scheduled_for,status,created_at) VALUES(?,?,?,?,?)",
                        (run_id, item["schedule_id"], scheduled_for, "dispatching", now),
                    )
                except sqlite3.IntegrityError:
                    continue
                conn.execute(
                    "UPDATE automation_schedules SET next_run_at=?,last_run_at=?,last_status='dispatching',updated_at=? WHERE schedule_id=?",
                    (next_run, now, now, item["schedule_id"]),
                )
                item["run_id"] = run_id
                item["scheduled_for"] = scheduled_for
                item["next_run_at"] = next_run
                claimed.append(item)
            conn.commit()
        return claimed

    def recover_interrupted_runs(self, older_than_seconds: int = 120) -> int:
        now = int(time.time())
        cutoff = now - max(60, min(int(older_than_seconds), 3600))
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT DISTINCT schedule_id FROM automation_schedule_runs WHERE status='dispatching' AND created_at<?",
                (cutoff,),
            ).fetchall()
            cur = conn.execute(
                "UPDATE automation_schedule_runs SET status='interrupted',error_code='scheduler_process_lost',detail_json=?,finished_at=? WHERE status='dispatching' AND created_at<?",
                (self._json({"reason": "scheduler_process_lost", "automatic_retry": False}), now, cutoff),
            )
            for row in rows:
                conn.execute("UPDATE automation_schedules SET last_status='interrupted',updated_at=? WHERE schedule_id=?", (now, row["schedule_id"]))
            conn.commit()
        return cur.rowcount

    def finish_run(self, run_id: str, status: str, task_ids: list[str] | None = None, error_code: str | None = None, detail: dict[str, Any] | None = None) -> None:
        now = int(time.time())
        task_ids_json = self._json(task_ids or [])
        detail_json = self._json(detail or {})
        with self._connection() as conn:
            row = conn.execute("SELECT schedule_id FROM automation_schedule_runs WHERE run_id=?", (run_id,)).fetchone()
            if row is None:
                return
            conn.execute(
                "UPDATE automation_schedule_runs SET status=?,task_ids_json=?,error_code=?,detail_json=?,finished_at=? WHERE run_id=?",
                (status, task_ids_json, error_code, detail_json, now, run_id),
            )
            conn.execute("UPDATE automation_schedules SET last_status=?,updated_at=? WHERE schedule_id=?", (status, now, row["schedule_id"]))
            conn.commit()

    def history(self, schedule_id: str, limit: int = 50) -> list[dict[str, Any]]:
        bounded = max(1, min(int(limit), 200))
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM automation_schedule_runs WHERE schedule_id=? ORDER BY created_at DESC LIMIT ?",
                (schedule_id, bounded),
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            for key in ("task_ids_json", "detail_json"):
                try:
                    item[key.removesuffix("_json")] = json.loads(item.pop(key))
                except (TypeError, json.JSONDecodeError):
                    item[key.removesuffix("_json")] = [] if key == "task_ids_json" else {}
            result.append(item)
        return result

    def renew_lease(self, owner_id: str, now: int, lease_seconds: int = 45) -> bool:
        with self._connection() as conn:
            cur = conn.execute(
                "UPDATE automation_scheduler_lease SET lease_until=?,updated_at=? WHERE singleton=1 AND owner_id=?",
                (int(now) + max(10, min(int(lease_seconds), 120)), int(now), owner_id),
            )
            conn.commit()
        return cur.rowcount == 1

    def release_lease(self, owner_id: str) -> None:
        with self._connection() as conn:
            conn.execute("DELETE FROM automation_scheduler_lease WHERE singleton=1 AND owner_id=?", (owner_id,))
            conn.commit()
