from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from cryptography.fernet import Fernet, InvalidToken
from app.storage.migration_backup import created_this_run


class AutomationUpdateStoreError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _now() -> int:
    return int(time.time())


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _decode(value: Any, fallback: Any):
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return fallback


class AutomationUpdateStore:
    """Additive persistence for opt-in updates, encrypted recreate snapshots and recovery state."""

    def __init__(self, path: Path | str, *, key_material: str | bytes | None = None, key_path: Path | str | None = None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.key_path = Path(key_path) if key_path is not None else self.path.with_name("navigation.key")
        self._lock = threading.RLock()
        self._fernet = self._build_fernet(key_material)
        self.initialize()

    def _build_fernet(self, key_material: str | bytes | None) -> Fernet:
        if key_material is None:
            env_value = os.environ.get("QNAP_NAVIGATION_ENCRYPTION_KEY", "")
            key_material = env_value if env_value.strip() else None
        if key_material is not None:
            raw = key_material.encode("utf-8") if isinstance(key_material, str) else key_material
            if not raw:
                raise AutomationUpdateStoreError("invalid_encryption_key", "Automation encryption key cannot be empty", 500)
            derived = hashlib.sha256(b"qnap-monitoring-navigation-v1:" + raw).digest()
            return Fernet(base64.urlsafe_b64encode(derived))
        self.key_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            info = self.key_path.lstat()
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                raise AutomationUpdateStoreError("unsafe_encryption_key_file", "Automation encryption key path is unsafe", 500)
            if stat.S_IMODE(info.st_mode) != 0o600:
                os.chmod(self.key_path, 0o600)
            key = self.key_path.read_bytes()
        except FileNotFoundError:
            key = Fernet.generate_key()
            try:
                fd = os.open(self.key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                try:
                    offset = 0
                    while offset < len(key):
                        offset += os.write(fd, key[offset:])
                    os.fsync(fd)
                finally:
                    os.close(fd)
            except FileExistsError:
                info = self.key_path.lstat()
                if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                    raise AutomationUpdateStoreError("unsafe_encryption_key_file", "Automation encryption key path is unsafe", 500)
                key = self.key_path.read_bytes()
        try:
            return Fernet(key)
        except Exception as exc:
            raise AutomationUpdateStoreError("invalid_encryption_key_file", "Restore navigation.key before using encrypted update snapshots", 500) from exc

    def _connect(self) -> sqlite3.Connection:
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
        with self._connection() as conn:
            row = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='automation_update_schema_version'").fetchone()
        if row:
            return
        stamp = _now()
        backup = self.path.with_name(f"{self.path.name}.pre-t06-2-auto-update-{stamp}.bak")
        suffix = 0
        while backup.exists():
            suffix += 1
            backup = self.path.with_name(f"{self.path.name}.pre-t06-2-auto-update-{stamp}-{suffix}.bak")
        source = sqlite3.connect(self.path, timeout=20)
        target = sqlite3.connect(backup)
        try:
            source.backup(target)
            target.commit()
        except Exception as exc:
            raise AutomationUpdateStoreError("database_backup_failed", "app.db backup failed; T06.2 migration was not started", 503) from exc
        finally:
            target.close()
            source.close()
        os.chmod(backup, 0o600)

    def initialize(self) -> None:
        with self._lock:
            self._backup_before_migration()
            with self._connection() as conn:
                conn.executescript(
                    """
                    BEGIN IMMEDIATE;
                    CREATE TABLE IF NOT EXISTS automation_update_schema_version (
                        singleton INTEGER PRIMARY KEY CHECK(singleton=1), version INTEGER NOT NULL, updated_at INTEGER NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS automation_update_policies (
                        container_id TEXT PRIMARY KEY,
                        identity_key TEXT,
                        auto_update_enabled INTEGER NOT NULL DEFAULT 0 CHECK(auto_update_enabled IN (0,1)),
                        check_interval_seconds INTEGER NOT NULL DEFAULT 21600,
                        last_check_at INTEGER NOT NULL DEFAULT 0,
                        last_update_at INTEGER NOT NULL DEFAULT 0,
                        cooldown_until INTEGER NOT NULL DEFAULT 0,
                        failure_count INTEGER NOT NULL DEFAULT 0,
                        circuit_open INTEGER NOT NULL DEFAULT 0 CHECK(circuit_open IN (0,1)),
                        cleanup_old_image INTEGER NOT NULL DEFAULT 0 CHECK(cleanup_old_image IN (0,1)),
                        recovery_enabled INTEGER NOT NULL DEFAULT 0 CHECK(recovery_enabled IN (0,1)),
                        recover_on_unhealthy INTEGER NOT NULL DEFAULT 1 CHECK(recover_on_unhealthy IN (0,1)),
                        recover_on_abnormal_exit INTEGER NOT NULL DEFAULT 1 CHECK(recover_on_abnormal_exit IN (0,1)),
                        recover_on_normal_exit INTEGER NOT NULL DEFAULT 0 CHECK(recover_on_normal_exit IN (0,1)),
                        recover_on_daemon_restart INTEGER NOT NULL DEFAULT 0 CHECK(recover_on_daemon_restart IN (0,1)),
                        cpu_threshold_percent REAL,
                        memory_threshold_percent REAL,
                        threshold_consecutive_samples INTEGER NOT NULL DEFAULT 3,
                        recovery_cooldown_seconds INTEGER NOT NULL DEFAULT 300,
                        max_recovery_attempts INTEGER NOT NULL DEFAULT 3,
                        mirror_id TEXT,
                        recovery_attempts INTEGER NOT NULL DEFAULT 0,
                        recovery_circuit_open INTEGER NOT NULL DEFAULT 0 CHECK(recovery_circuit_open IN (0,1)),
                        manual_stopped INTEGER NOT NULL DEFAULT 0 CHECK(manual_stopped IN (0,1)),
                        last_state TEXT NOT NULL DEFAULT 'unknown',
                        last_seen_at INTEGER NOT NULL DEFAULT 0,
                        updated_at INTEGER NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_automation_update_due ON automation_update_policies(auto_update_enabled,last_check_at);
                    CREATE TABLE IF NOT EXISTS automation_update_plans (
                        plan_id TEXT PRIMARY KEY,
                        container_id TEXT NOT NULL,
                        image_reference TEXT NOT NULL,
                        old_image_id TEXT NOT NULL,
                        target_image_id TEXT NOT NULL,
                        original_name TEXT NOT NULL,
                        backup_name TEXT NOT NULL,
                        replacement_container_id TEXT,
                        snapshot_enc TEXT NOT NULL,
                        old_running INTEGER NOT NULL DEFAULT 1,
                        state TEXT NOT NULL,
                        error_code TEXT,
                        created_at INTEGER NOT NULL,
                        expires_at INTEGER NOT NULL,
                        cleanup_after INTEGER NOT NULL DEFAULT 0,
                        updated_at INTEGER NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_automation_update_plans_state ON automation_update_plans(state,created_at);
                    CREATE TABLE IF NOT EXISTS automation_update_runs (
                        run_id TEXT PRIMARY KEY,
                        plan_id TEXT NOT NULL,
                        container_id_before TEXT NOT NULL,
                        container_id_after TEXT,
                        old_image_id TEXT NOT NULL,
                        new_image_id TEXT NOT NULL,
                        status TEXT NOT NULL,
                        error_code TEXT,
                        detail_json TEXT NOT NULL DEFAULT '{}',
                        created_at INTEGER NOT NULL,
                        finished_at INTEGER
                    );
                    CREATE INDEX IF NOT EXISTS idx_automation_update_runs_created ON automation_update_runs(created_at DESC);
                    CREATE TABLE IF NOT EXISTS automation_recovery_state (
                        container_id TEXT PRIMARY KEY,
                        consecutive_cpu INTEGER NOT NULL DEFAULT 0,
                        consecutive_memory INTEGER NOT NULL DEFAULT 0,
                        last_recovery_at INTEGER NOT NULL DEFAULT 0,
                        last_reason TEXT,
                        last_event_at INTEGER NOT NULL DEFAULT 0,
                        updated_at INTEGER NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS automation_update_runtime (
                        singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                        last_event_cursor INTEGER NOT NULL DEFAULT 0,
                        engine_restart_seen_at INTEGER NOT NULL DEFAULT 0,
                        updated_at INTEGER NOT NULL
                    );
                    INSERT INTO automation_update_runtime(singleton,last_event_cursor,engine_restart_seen_at,updated_at)
                        VALUES(1,0,0,0) ON CONFLICT(singleton) DO NOTHING;
                    INSERT INTO automation_update_schema_version(singleton,version,updated_at)
                        VALUES(1,1,strftime('%s','now'))
                        ON CONFLICT(singleton) DO UPDATE SET version=MAX(version,1),updated_at=excluded.updated_at;
                    COMMIT;
                    """
                )
                columns = {row[1] for row in conn.execute("PRAGMA table_info(automation_update_plans)").fetchall()}
                if "cleanup_after" not in columns:
                    conn.execute("ALTER TABLE automation_update_plans ADD COLUMN cleanup_after INTEGER NOT NULL DEFAULT 0")
                policy_columns = {row[1] for row in conn.execute("PRAGMA table_info(automation_update_policies)").fetchall()}
                if "mirror_id" not in policy_columns:
                    conn.execute("ALTER TABLE automation_update_policies ADD COLUMN mirror_id TEXT")

    @staticmethod
    def _policy_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        item = dict(row)
        for key in ("auto_update_enabled", "circuit_open", "cleanup_old_image", "recovery_enabled", "recover_on_unhealthy", "recover_on_abnormal_exit", "recover_on_normal_exit", "recover_on_daemon_restart", "recovery_circuit_open", "manual_stopped"):
            item[key] = bool(item.get(key))
        return item

    def upsert_policy(self, container_id: str, values: dict[str, Any], identity_key: str | None = None) -> dict[str, Any]:
        now = _now()
        fields = {
            "identity_key": identity_key,
            "auto_update_enabled": int(bool(values.get("auto_update_enabled", False))),
            "check_interval_seconds": int(values.get("check_interval_seconds", 21600)),
            "cleanup_old_image": int(bool(values.get("cleanup_old_image", False))),
            "recovery_enabled": int(bool(values.get("recovery_enabled", False))),
            "recover_on_unhealthy": int(bool(values.get("recover_on_unhealthy", True))),
            "recover_on_abnormal_exit": int(bool(values.get("recover_on_abnormal_exit", True))),
            "recover_on_normal_exit": int(bool(values.get("recover_on_normal_exit", False))),
            "recover_on_daemon_restart": int(bool(values.get("recover_on_daemon_restart", False))),
            "cpu_threshold_percent": values.get("cpu_threshold_percent"),
            "memory_threshold_percent": values.get("memory_threshold_percent"),
            "threshold_consecutive_samples": int(values.get("threshold_consecutive_samples", 3)),
            "recovery_cooldown_seconds": int(values.get("recovery_cooldown_seconds", 300)),
            "max_recovery_attempts": int(values.get("max_recovery_attempts", 3)),
            "mirror_id": str(values.get("mirror_id") or "").strip() or None,
            "updated_at": now,
        }
        with self._lock, self._connection() as conn:
            conn.execute(
                """INSERT INTO automation_update_policies(
                    container_id,identity_key,auto_update_enabled,check_interval_seconds,cleanup_old_image,
                    recovery_enabled,recover_on_unhealthy,recover_on_abnormal_exit,recover_on_normal_exit,
                    recover_on_daemon_restart,cpu_threshold_percent,memory_threshold_percent,
                    threshold_consecutive_samples,recovery_cooldown_seconds,max_recovery_attempts,mirror_id,updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(container_id) DO UPDATE SET
                    identity_key=COALESCE(excluded.identity_key,automation_update_policies.identity_key),
                    auto_update_enabled=excluded.auto_update_enabled,
                    check_interval_seconds=excluded.check_interval_seconds,
                    cleanup_old_image=excluded.cleanup_old_image,
                    recovery_enabled=excluded.recovery_enabled,
                    recover_on_unhealthy=excluded.recover_on_unhealthy,
                    recover_on_abnormal_exit=excluded.recover_on_abnormal_exit,
                    recover_on_normal_exit=excluded.recover_on_normal_exit,
                    recover_on_daemon_restart=excluded.recover_on_daemon_restart,
                    cpu_threshold_percent=excluded.cpu_threshold_percent,
                    memory_threshold_percent=excluded.memory_threshold_percent,
                    threshold_consecutive_samples=excluded.threshold_consecutive_samples,
                    recovery_cooldown_seconds=excluded.recovery_cooldown_seconds,
                    max_recovery_attempts=excluded.max_recovery_attempts,
                    mirror_id=excluded.mirror_id,
                    updated_at=excluded.updated_at""",
                (container_id, fields["identity_key"], fields["auto_update_enabled"], fields["check_interval_seconds"], fields["cleanup_old_image"], fields["recovery_enabled"], fields["recover_on_unhealthy"], fields["recover_on_abnormal_exit"], fields["recover_on_normal_exit"], fields["recover_on_daemon_restart"], fields["cpu_threshold_percent"], fields["memory_threshold_percent"], fields["threshold_consecutive_samples"], fields["recovery_cooldown_seconds"], fields["max_recovery_attempts"], fields["mirror_id"], now),
            )
            row = conn.execute("SELECT * FROM automation_update_policies WHERE container_id=?", (container_id,)).fetchone()
        return self._policy_dict(row) or {}

    def update_policy_identity(self, container_id: str, identity_key: str) -> None:
        with self._lock, self._connection() as conn:
            conn.execute("UPDATE automation_update_policies SET identity_key=?,updated_at=? WHERE container_id=?", (str(identity_key)[:191], _now(), container_id))

    def get_policy(self, container_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM automation_update_policies WHERE container_id=?", (container_id,)).fetchone()
        return self._policy_dict(row)

    def list_policies(self, *, enabled_only: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM automation_update_policies"
        if enabled_only:
            sql += " WHERE auto_update_enabled=1 OR recovery_enabled=1"
        sql += " ORDER BY updated_at DESC LIMIT 500"
        with self._connection() as conn:
            rows = conn.execute(sql).fetchall()
        return [self._policy_dict(row) for row in rows if row]

    def delete_policy(self, container_id: str) -> bool:
        with self._lock, self._connection() as conn:
            cursor = conn.execute("DELETE FROM automation_update_policies WHERE container_id=?", (container_id,))
        return cursor.rowcount > 0

    def update_policy_runtime(self, old_container_id: str, **values: Any) -> None:
        allowed = {"container_id", "last_check_at", "last_update_at", "cooldown_until", "failure_count", "circuit_open", "recovery_attempts", "recovery_circuit_open", "manual_stopped", "last_state", "last_seen_at"}
        updates = {key: value for key, value in values.items() if key in allowed}
        if not updates:
            return
        updates["updated_at"] = _now()
        assignments = ",".join(f"{key}=?" for key in updates)
        with self._lock, self._connection() as conn:
            conn.execute(f"UPDATE automation_update_policies SET {assignments} WHERE container_id=?", (*updates.values(), old_container_id))

    def save_plan(self, *, container_id: str, image_reference: str, old_image_id: str, target_image_id: str, original_name: str, backup_name: str, snapshot: dict[str, Any], old_running: bool, ttl_seconds: int = 3600) -> dict[str, Any]:
        now = _now()
        plan_id = str(uuid.uuid4())
        snapshot_bytes = _json(snapshot).encode("utf-8")
        if len(snapshot_bytes) > 1024 * 1024:
            raise AutomationUpdateStoreError("snapshot_too_large", "Container configuration snapshot exceeds the 1 MiB safety limit", 413)
        encrypted = self._fernet.encrypt(snapshot_bytes).decode("ascii")
        with self._lock, self._connection() as conn:
            conn.execute(
                "INSERT INTO automation_update_plans(plan_id,container_id,image_reference,old_image_id,target_image_id,original_name,backup_name,snapshot_enc,old_running,state,created_at,expires_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,'previewed',?,?,?)",
                (plan_id, container_id, image_reference, old_image_id, target_image_id, original_name, backup_name, encrypted, int(old_running), now, now + max(60, min(int(ttl_seconds), 86400)), now),
            )
            row = conn.execute("SELECT * FROM automation_update_plans WHERE plan_id=?", (plan_id,)).fetchone()
        return self._plan_dict(row, decrypt=True) or {}

    def _plan_dict(self, row: sqlite3.Row | None, *, decrypt: bool = False) -> dict[str, Any] | None:
        if row is None:
            return None
        item = dict(row)
        if decrypt:
            try:
                item["snapshot"] = json.loads(self._fernet.decrypt(item.pop("snapshot_enc").encode("ascii")).decode("utf-8"))
            except (InvalidToken, ValueError, UnicodeDecodeError) as exc:
                raise AutomationUpdateStoreError("snapshot_decryption_failed", "The saved update snapshot cannot be decrypted; restore navigation.key", 500) from exc
        else:
            item.pop("snapshot_enc", None)
        return item

    def get_plan(self, plan_id: str, *, decrypt: bool = False) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM automation_update_plans WHERE plan_id=?", (plan_id,)).fetchone()
        return self._plan_dict(row, decrypt=decrypt)

    def list_pending_plans(self) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute("SELECT * FROM automation_update_plans WHERE state IN ('old_stopped','old_renamed','replacement_created','replacement_started','rollback_required') ORDER BY created_at LIMIT 100").fetchall()
        return [self._plan_dict(row, decrypt=True) for row in rows if row]

    def update_plan(self, plan_id: str, *, state: str | None = None, replacement_container_id: str | None = None, error_code: str | None = None, cleanup_after: int | None = None) -> None:
        updates: dict[str, Any] = {"updated_at": _now()}
        if state is not None:
            updates["state"] = state
        if replacement_container_id is not None:
            updates["replacement_container_id"] = replacement_container_id
        if error_code is not None:
            updates["error_code"] = error_code[:80]
        if cleanup_after is not None:
            updates["cleanup_after"] = int(cleanup_after)
        assignments = ",".join(f"{key}=?" for key in updates)
        with self._lock, self._connection() as conn:
            conn.execute(f"UPDATE automation_update_plans SET {assignments} WHERE plan_id=?", (*updates.values(), plan_id))

    def mark_plan_queued(self, plan_id: str) -> bool:
        with self._lock, self._connection() as conn:
            cursor = conn.execute("UPDATE automation_update_plans SET state='queued',updated_at=? WHERE plan_id=? AND state='previewed' AND expires_at> ?", (_now(), plan_id, _now()))
        return cursor.rowcount == 1

    def list_cleanup_plans(self, now: int | None = None) -> list[dict[str, Any]]:
        current = _now() if now is None else int(now)
        with self._connection() as conn:
            rows = conn.execute("SELECT * FROM automation_update_plans WHERE state='completed' AND cleanup_after>0 AND cleanup_after<=? ORDER BY cleanup_after LIMIT 100", (current,)).fetchall()
        return [self._plan_dict(row, decrypt=False) for row in rows if row]

    def create_run(self, plan: dict[str, Any], status: str = "queued") -> str:
        run_id = str(uuid.uuid4())
        with self._lock, self._connection() as conn:
            conn.execute(
                "INSERT INTO automation_update_runs(run_id,plan_id,container_id_before,old_image_id,new_image_id,status,created_at) VALUES(?,?,?,?,?,?,?)",
                (run_id, plan["plan_id"], plan["container_id"], plan["old_image_id"], plan["target_image_id"], status, _now()),
            )
        return run_id

    def finish_run(self, run_id: str, status: str, *, container_id_after: str | None = None, error_code: str | None = None, detail: dict[str, Any] | None = None) -> None:
        with self._lock, self._connection() as conn:
            conn.execute(
                "UPDATE automation_update_runs SET status=?,container_id_after=?,error_code=?,detail_json=?,finished_at=? WHERE run_id=?",
                (status, container_id_after, (error_code or "")[:80] or None, _json(detail or {})[:4096], _now(), run_id),
            )

    def list_runs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute("SELECT * FROM automation_update_runs ORDER BY created_at DESC LIMIT ?", (max(1, min(int(limit), 200)),)).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["detail"] = _decode(item.pop("detail_json", "{}"), {})
            result.append(item)
        return result

    def get_runtime(self) -> dict[str, int]:
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM automation_update_runtime WHERE singleton=1").fetchone()
        return dict(row) if row else {"last_event_cursor": 0, "engine_restart_seen_at": 0}

    def set_event_cursor(self, cursor: int) -> None:
        with self._lock, self._connection() as conn:
            conn.execute("UPDATE automation_update_runtime SET last_event_cursor=?,updated_at=? WHERE singleton=1", (max(0, int(cursor)), _now()))

    def recovery_state(self, container_id: str) -> dict[str, Any]:
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM automation_recovery_state WHERE container_id=?", (container_id,)).fetchone()
        return dict(row) if row else {"container_id": container_id, "consecutive_cpu": 0, "consecutive_memory": 0, "last_recovery_at": 0, "last_reason": None}

    def set_recovery_state(self, container_id: str, **values: Any) -> None:
        allowed = {"consecutive_cpu", "consecutive_memory", "last_recovery_at", "last_reason", "last_event_at"}
        clean = {key: value for key, value in values.items() if key in allowed}
        clean["updated_at"] = _now()
        with self._lock, self._connection() as conn:
            exists = conn.execute("SELECT 1 FROM automation_recovery_state WHERE container_id=?", (container_id,)).fetchone()
            if exists:
                assignments = ",".join(f"{key}=?" for key in clean)
                conn.execute(f"UPDATE automation_recovery_state SET {assignments} WHERE container_id=?", (*clean.values(), container_id))
            else:
                columns = ["container_id", *clean.keys()]
                placeholders = ",".join("?" for _ in columns)
                conn.execute(f"INSERT INTO automation_recovery_state({','.join(columns)}) VALUES({placeholders})", (container_id, *clean.values()))
