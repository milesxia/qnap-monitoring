from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any


SCHEMA_VERSION = 1


class DockerDB:
    """Additive V11 Docker-management schema stored in the existing app.db.

    This module deliberately does not connect to Docker Engine. Engine access is
    introduced in a later task after the API and permission boundaries are tested.
    """

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._initialized = False

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=15, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=10000")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def initialize(self) -> None:
        if self._initialized:
            return
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS v11_schema_migrations ("
                "version INTEGER PRIMARY KEY, applied_at INTEGER NOT NULL, checksum TEXT NOT NULL)"
            )
            row = conn.execute(
                "SELECT COALESCE(MAX(version), 0) FROM v11_schema_migrations"
            ).fetchone()
            current = int(row[0])
            if current < 1:
                self._migration_1(conn)
                conn.execute(
                    "INSERT INTO v11_schema_migrations(version, applied_at, checksum) VALUES(?,?,?)",
                    (1, int(time.time()), "v11-t02-additive-docker-foundation-v1"),
                )
            conn.commit()
            self._initialized = True

    @staticmethod
    def _migration_1(conn: sqlite3.Connection) -> None:
        statements = [
            """CREATE TABLE IF NOT EXISTS v11_docker_nodes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL COLLATE NOCASE UNIQUE,
                kind TEXT NOT NULL CHECK(kind IN ('local','agent')),
                endpoint_url TEXT,
                enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
                status TEXT NOT NULL DEFAULT 'unknown',
                last_seen_at INTEGER,
                metadata_json TEXT NOT NULL DEFAULT '{}',
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            )""",
            """CREATE TABLE IF NOT EXISTS v11_docker_apps (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                node_id INTEGER NOT NULL REFERENCES v11_docker_nodes(id) ON DELETE CASCADE,
                container_id TEXT NOT NULL,
                title TEXT NOT NULL,
                icon TEXT NOT NULL DEFAULT '',
                group_key TEXT NOT NULL DEFAULT 'ungrouped',
                internal_url TEXT NOT NULL DEFAULT '',
                external_url TEXT NOT NULL DEFAULT '',
                address_mode TEXT NOT NULL DEFAULT 'auto'
                    CHECK(address_mode IN ('auto','lan','wan')),
                hidden INTEGER NOT NULL DEFAULT 0 CHECK(hidden IN (0,1)),
                sort_order INTEGER NOT NULL DEFAULT 0,
                discovery_source TEXT NOT NULL DEFAULT 'manual'
                    CHECK(discovery_source IN ('manual','docker_label','discovery')),
                metadata_json TEXT NOT NULL DEFAULT '{}',
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                UNIQUE(node_id, container_id)
            )""",
            "CREATE INDEX IF NOT EXISTS idx_v11_docker_apps_node_sort ON v11_docker_apps(node_id, sort_order, id)",
            """CREATE TABLE IF NOT EXISTS v11_docker_tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                node_id INTEGER REFERENCES v11_docker_nodes(id) ON DELETE SET NULL,
                task_type TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued'
                    CHECK(status IN ('queued','running','succeeded','failed','cancelled')),
                request_json TEXT NOT NULL DEFAULT '{}',
                result_json TEXT NOT NULL DEFAULT '{}',
                error_message TEXT NOT NULL DEFAULT '',
                requested_by INTEGER,
                created_at INTEGER NOT NULL,
                started_at INTEGER,
                finished_at INTEGER
            )""",
            "CREATE INDEX IF NOT EXISTS idx_v11_docker_tasks_status_created ON v11_docker_tasks(status, created_at)",
            """CREATE TABLE IF NOT EXISTS v11_docker_settings (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL,
                updated_at INTEGER NOT NULL
            )""",
            """CREATE TABLE IF NOT EXISTS v11_agent_credentials (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                node_id INTEGER NOT NULL REFERENCES v11_docker_nodes(id) ON DELETE CASCADE,
                token_hash TEXT NOT NULL UNIQUE,
                created_at INTEGER NOT NULL,
                expires_at INTEGER,
                revoked_at INTEGER
            )""",
            "CREATE INDEX IF NOT EXISTS idx_v11_agent_credentials_node ON v11_agent_credentials(node_id)",
        ]
        for statement in statements:
            conn.execute(statement)

    def schema_status(self) -> dict[str, Any]:
        self.initialize()
        with self._lock, self._connect() as conn:
            version = int(conn.execute(
                "SELECT COALESCE(MAX(version),0) FROM v11_schema_migrations"
            ).fetchone()[0])
            tables = [row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'v11_%' ORDER BY name"
            ).fetchall()]
        return {"schema_version": version, "tables": tables, "ready": version >= SCHEMA_VERSION}

    def list_nodes(self) -> list[dict[str, Any]]:
        self.initialize()
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT id,name,kind,endpoint_url,enabled,status,last_seen_at,metadata_json,created_at,updated_at "
                "FROM v11_docker_nodes ORDER BY name COLLATE NOCASE"
            ).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            try:
                item["metadata"] = json.loads(item.pop("metadata_json") or "{}")
            except (TypeError, json.JSONDecodeError):
                item["metadata"] = {}
                item.pop("metadata_json", None)
            result.append(item)
        return result
