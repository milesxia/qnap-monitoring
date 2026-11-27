from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import Iterator
from pathlib import Path
from typing import Any


class DiscoveryStateError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _now() -> int:
    return int(time.time())


def candidate_identity(node_id: str, container_id: str) -> str:
    raw = f"{node_id}:{container_id.lower()}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:32]


class NavigationDiscoveryStore:
    """Durable, bounded discovery state; it never stores raw Docker labels."""

    VALID_STATES = {"pending", "accepted", "ignored", "suppressed"}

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

    def initialize(self) -> None:
        with self._lock, self._connection() as conn:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS navigation_discovery_schema_version (
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                    version INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                )"""
            )
            conn.execute(
                """CREATE TABLE IF NOT EXISTS navigation_discovery_candidates (
                    candidate_id TEXT PRIMARY KEY,
                    node_id TEXT NOT NULL,
                    container_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    image TEXT NOT NULL DEFAULT '',
                    state TEXT NOT NULL DEFAULT 'unknown',
                    status TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL,
                    group_name TEXT,
                    icon_ref TEXT,
                    suggested_internal_url TEXT,
                    suggested_external_url TEXT,
                    web_capable INTEGER NOT NULL DEFAULT 0,
                    hidden_by_label INTEGER NOT NULL DEFAULT 0,
                    lifecycle_state TEXT NOT NULL DEFAULT 'pending'
                        CHECK(lifecycle_state IN ('pending','accepted','ignored','suppressed')),
                    presence_state TEXT NOT NULL DEFAULT 'active'
                        CHECK(presence_state IN ('active','missing')),
                    card_id TEXT,
                    fingerprint TEXT NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    first_seen_at INTEGER NOT NULL,
                    last_seen_at INTEGER NOT NULL,
                    missing_since INTEGER,
                    updated_at INTEGER NOT NULL,
                    UNIQUE(node_id, container_id)
                )"""
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_navigation_discovery_state ON navigation_discovery_candidates(lifecycle_state,presence_state,last_seen_at DESC)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_navigation_discovery_name ON navigation_discovery_candidates(name COLLATE NOCASE)")
            conn.execute(
                "INSERT INTO navigation_discovery_schema_version(singleton,version,updated_at) VALUES(1,1,?) "
                "ON CONFLICT(singleton) DO UPDATE SET version=MAX(navigation_discovery_schema_version.version,1),updated_at=excluded.updated_at",
                (_now(),),
            )
            conn.commit()

    @staticmethod
    def _decode(row: sqlite3.Row) -> dict[str, Any]:
        try:
            metadata = json.loads(row["metadata_json"] or "{}")
        except (TypeError, json.JSONDecodeError):
            metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}
        return {
            "candidate_id": row["candidate_id"],
            "node_id": row["node_id"],
            "container_id": row["container_id"],
            "name": row["name"],
            "image": row["image"],
            "state": row["state"],
            "status": row["status"],
            "title": row["title"],
            "group_name": row["group_name"],
            "icon_ref": row["icon_ref"],
            "suggested_internal_url": row["suggested_internal_url"],
            "suggested_external_url": row["suggested_external_url"],
            "web_capable": bool(row["web_capable"]),
            "hidden_by_label": bool(row["hidden_by_label"]),
            "lifecycle_state": row["lifecycle_state"],
            "presence_state": row["presence_state"],
            "card_id": row["card_id"],
            "fingerprint": row["fingerprint"],
            "metadata": metadata,
            "first_seen_at": int(row["first_seen_at"]),
            "last_seen_at": int(row["last_seen_at"]),
            "missing_since": row["missing_since"],
            "updated_at": int(row["updated_at"]),
        }

    def upsert_snapshot(self, candidates: list[dict[str, Any]], *, inventory_complete: bool) -> dict[str, int]:
        now = _now()
        seen: set[tuple[str, str]] = set()
        inserted = updated = 0
        with self._lock, self._connection() as conn:
            for candidate in candidates:
                node_id = str(candidate.get("node_id", "local"))
                container_id = str(candidate.get("container_id", "")).lower()
                if node_id != "local" or not container_id:
                    continue
                seen.add((node_id, container_id))
                candidate_id = candidate_identity(node_id, container_id)
                metadata = candidate.get("metadata") if isinstance(candidate.get("metadata"), dict) else {}
                metadata_json = json.dumps(metadata, ensure_ascii=False, separators=(",", ":"))
                if len(metadata_json.encode("utf-8")) > 8192:
                    metadata_json = "{}"
                values = (
                    candidate_id, node_id, container_id,
                    str(candidate.get("name", container_id[:12]))[:160],
                    str(candidate.get("image", ""))[:256],
                    str(candidate.get("state", "unknown"))[:40],
                    str(candidate.get("status", ""))[:160],
                    str(candidate.get("title", candidate.get("name", container_id[:12])))[:120],
                    str(candidate.get("group_name"))[:64] if candidate.get("group_name") else None,
                    str(candidate.get("icon_ref"))[:512] if candidate.get("icon_ref") else None,
                    str(candidate.get("suggested_internal_url"))[:2048] if candidate.get("suggested_internal_url") else None,
                    str(candidate.get("suggested_external_url"))[:2048] if candidate.get("suggested_external_url") else None,
                    1 if candidate.get("web_capable") else 0,
                    1 if candidate.get("hidden_by_label") else 0,
                    "suppressed" if candidate.get("hidden_by_label") else "pending",
                    str(candidate.get("fingerprint", ""))[:64], metadata_json, now, now, now,
                )
                existing = conn.execute(
                    "SELECT candidate_id,lifecycle_state,first_seen_at FROM navigation_discovery_candidates WHERE node_id=? AND container_id=?",
                    (node_id, container_id),
                ).fetchone()
                if existing is None:
                    conn.execute(
                        """INSERT INTO navigation_discovery_candidates(
                            candidate_id,node_id,container_id,name,image,state,status,title,group_name,icon_ref,
                            suggested_internal_url,suggested_external_url,web_capable,hidden_by_label,lifecycle_state,
                            presence_state,card_id,fingerprint,metadata_json,first_seen_at,last_seen_at,missing_since,updated_at
                        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'active',NULL,?,?,?,?,NULL,?)""",
                        values,
                    )
                    inserted += 1
                else:
                    old_state = existing["lifecycle_state"]
                    # An explicit ignore/accept decision is sticky across routine scans.
                    lifecycle = old_state if old_state in {"accepted", "ignored"} else ("suppressed" if candidate.get("hidden_by_label") else "pending")
                    conn.execute(
                        """UPDATE navigation_discovery_candidates SET
                            name=?,image=?,state=?,status=?,title=?,group_name=?,icon_ref=?,
                            suggested_internal_url=?,suggested_external_url=?,web_capable=?,hidden_by_label=?,
                            lifecycle_state=?,presence_state='active',fingerprint=?,metadata_json=?,last_seen_at=?,
                            missing_since=NULL,updated_at=? WHERE candidate_id=?""",
                        (
                            values[3], values[4], values[5], values[6], values[7], values[8], values[9],
                            values[10], values[11], values[12], values[13], lifecycle, values[15], values[16],
                            now, now, existing["candidate_id"],
                        ),
                    )
                    updated += 1
            marked_missing = 0
            if inventory_complete:
                rows = conn.execute(
                    "SELECT candidate_id,node_id,container_id,lifecycle_state FROM navigation_discovery_candidates WHERE presence_state='active'"
                ).fetchall()
                for row in rows:
                    if (row["node_id"], row["container_id"]) not in seen:
                        conn.execute(
                            "UPDATE navigation_discovery_candidates SET presence_state='missing',missing_since=?,updated_at=? WHERE candidate_id=?",
                            (now, now, row["candidate_id"]),
                        )
                        marked_missing += 1
            conn.commit()
        return {"inserted": inserted, "updated": updated, "marked_missing": marked_missing}

    def list_candidates(self, *, lifecycle_state: str | None = None, presence_state: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        if lifecycle_state is not None and lifecycle_state not in self.VALID_STATES:
            raise DiscoveryStateError("invalid_candidate_state", "Unknown discovery candidate state", 422)
        if presence_state is not None and presence_state not in {"active", "missing"}:
            raise DiscoveryStateError("invalid_presence_state", "Unknown discovery presence state", 422)
        bounded = max(1, min(int(limit), 200))
        clauses: list[str] = []
        values: list[Any] = []
        if lifecycle_state:
            clauses.append("lifecycle_state=?")
            values.append(lifecycle_state)
        if presence_state:
            clauses.append("presence_state=?")
            values.append(presence_state)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with self._lock, self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM navigation_discovery_candidates" + where + " ORDER BY last_seen_at DESC,name COLLATE NOCASE LIMIT ?",
                (*values, bounded),
            ).fetchall()
            return [self._decode(row) for row in rows]

    def get_candidate(self, candidate_id: str) -> dict[str, Any]:
        with self._lock, self._connection() as conn:
            row = conn.execute("SELECT * FROM navigation_discovery_candidates WHERE candidate_id=?", (candidate_id,)).fetchone()
            if row is None:
                raise DiscoveryStateError("candidate_not_found", "Discovery candidate was not found", 404)
            return self._decode(row)

    def set_lifecycle(self, candidate_id: str, state: str, *, card_id: str | None = None) -> dict[str, Any]:
        if state not in self.VALID_STATES:
            raise DiscoveryStateError("invalid_candidate_state", "Unknown discovery candidate state", 422)
        with self._lock, self._connection() as conn:
            row = conn.execute("SELECT candidate_id FROM navigation_discovery_candidates WHERE candidate_id=?", (candidate_id,)).fetchone()
            if row is None:
                raise DiscoveryStateError("candidate_not_found", "Discovery candidate was not found", 404)
            conn.execute(
                "UPDATE navigation_discovery_candidates SET lifecycle_state=?,card_id=COALESCE(?,card_id),updated_at=? WHERE candidate_id=?",
                (state, card_id, _now(), candidate_id),
            )
            conn.commit()
        return self.get_candidate(candidate_id)
