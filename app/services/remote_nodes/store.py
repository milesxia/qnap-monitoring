from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

from app.services.integration_engine.security import SecretBox

# Finished Agent jobs are kept this long; their results are read within seconds.
JOB_RETENTION_SECONDS = 3600


class RemoteNodeError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _safe_json(value: str, fallback):
    try:
        return json.loads(value)
    except (TypeError, ValueError, json.JSONDecodeError):
        return fallback


class RemoteNodeStore:
    """Persistent node, enrollment and short-lived command queue storage.

    SSH passwords/private keys and Agent shared secrets are encrypted with the
    existing T07.1 SecretBox key. Public node metadata never contains secrets.
    """

    def __init__(self, data_dir: str | Path):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.store_dir = self.data_dir / "remote-nodes"
        self.store_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.store_dir.is_symlink():
            raise RemoteNodeError("remote_store_symlink_rejected", "The remote node storage directory cannot be a symbolic link", 500)
        os.chmod(self.store_dir, 0o700)
        self.path = self.store_dir / "remote-nodes.db"
        self.secrets = SecretBox(self.data_dir)
        self.initialize()

    def connect(self):
        if self.path.is_symlink():
            raise RemoteNodeError("remote_database_symlink_rejected", "The remote node database cannot be a symbolic link", 500)
        db = sqlite3.connect(self.path, timeout=20)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=20000")
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def initialize(self):
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
            CREATE TABLE IF NOT EXISTS remote_nodes (
                node_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                transport TEXT NOT NULL CHECK(transport IN ('ssh','agent')),
                host TEXT NOT NULL DEFAULT '',
                port INTEGER NOT NULL DEFAULT 22,
                username TEXT NOT NULL DEFAULT '',
                docker_binary TEXT NOT NULL DEFAULT 'docker',
                auth_method TEXT NOT NULL DEFAULT 'key',
                credentials_encrypted TEXT NOT NULL DEFAULT '',
                host_key_type TEXT NOT NULL DEFAULT '',
                host_key_data TEXT NOT NULL DEFAULT '',
                host_key_fingerprint TEXT NOT NULL DEFAULT '',
                pending_host_key_type TEXT NOT NULL DEFAULT '',
                pending_host_key_data TEXT NOT NULL DEFAULT '',
                pending_host_key_fingerprint TEXT NOT NULL DEFAULT '',
                pending_host_key_expires INTEGER NOT NULL DEFAULT 0,
                agent_secret_encrypted TEXT NOT NULL DEFAULT '',
                pending_agent_secret_encrypted TEXT NOT NULL DEFAULT '',
                pending_agent_secret_expires INTEGER NOT NULL DEFAULT 0,
                agent_version TEXT NOT NULL DEFAULT '',
                agent_platform TEXT NOT NULL DEFAULT '',
                agent_arch TEXT NOT NULL DEFAULT '',
                capabilities_json TEXT NOT NULL DEFAULT '[]',
                telemetry_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'unknown',
                last_seen_at INTEGER NOT NULL DEFAULT 0,
                last_error_code TEXT NOT NULL DEFAULT '',
                mutations_enabled INTEGER NOT NULL DEFAULT 0,
                file_roots_json TEXT NOT NULL DEFAULT '["/share/Container"]',
                compose_roots_json TEXT NOT NULL DEFAULT '["/share/Container"]',
                enabled INTEGER NOT NULL DEFAULT 1,
                revoked_at INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_remote_nodes_status ON remote_nodes(status,enabled);
            CREATE TABLE IF NOT EXISTS remote_enrollments (
                enrollment_id TEXT PRIMARY KEY,
                token_hash TEXT NOT NULL UNIQUE,
                node_name TEXT NOT NULL,
                created_by TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                expires_at INTEGER NOT NULL,
                used_at INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS remote_agent_nonces (
                node_id TEXT NOT NULL,
                nonce TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                PRIMARY KEY(node_id,nonce),
                FOREIGN KEY(node_id) REFERENCES remote_nodes(node_id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_remote_agent_nonces_created ON remote_agent_nonces(created_at);
            CREATE TABLE IF NOT EXISTS remote_agent_jobs (
                job_id TEXT PRIMARY KEY,
                node_id TEXT NOT NULL,
                job_type TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued',
                created_at INTEGER NOT NULL,
                expires_at INTEGER NOT NULL,
                claimed_at INTEGER NOT NULL DEFAULT 0,
                finished_at INTEGER NOT NULL DEFAULT 0,
                result_json TEXT NOT NULL DEFAULT '{}',
                error_code TEXT NOT NULL DEFAULT '',
                FOREIGN KEY(node_id) REFERENCES remote_nodes(node_id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_remote_agent_jobs_queue ON remote_agent_jobs(node_id,status,created_at);
            CREATE TABLE IF NOT EXISTS remote_node_metrics (
                node_id TEXT NOT NULL,
                at INTEGER NOT NULL,
                cpu REAL,
                load1 REAL,
                mem_total INTEGER,
                mem_used INTEGER,
                disk_total INTEGER,
                disk_used INTEGER,
                rx_rate REAL,
                tx_rate REAL,
                PRIMARY KEY(node_id, at),
                FOREIGN KEY(node_id) REFERENCES remote_nodes(node_id) ON DELETE CASCADE
            );
            """)
            # Additive migrations for databases created by earlier T07 repair previews.
            columns = {row[1] for row in db.execute("PRAGMA table_info(remote_nodes)")}
            additions = {
                "pending_agent_secret_encrypted": "TEXT NOT NULL DEFAULT ''",
                "pending_agent_secret_expires": "INTEGER NOT NULL DEFAULT 0",
                "revoked_at": "INTEGER NOT NULL DEFAULT 0",
                "docker_binary": "TEXT NOT NULL DEFAULT 'docker'",
                # When the Agent's secret was set (enrolment or the last rotation).
                "agent_secret_rotated_at": "INTEGER NOT NULL DEFAULT 0",
                "expiry_warned_at": "INTEGER NOT NULL DEFAULT 0",
            }
            for name, definition in additions.items():
                if name not in columns:
                    db.execute(f"ALTER TABLE remote_nodes ADD COLUMN {name} {definition}")
            db.execute("UPDATE remote_nodes SET agent_secret_rotated_at=created_at WHERE transport='agent' AND agent_secret_rotated_at=0")
            db.execute("PRAGMA user_version=1")
        self.path.chmod(0o600)

    def create_ssh_node(self, *, name: str, host: str, port: int, username: str, docker_binary: str,
                        auth_method: str, credentials: dict, mutations_enabled: bool,
                        file_roots: list[str], compose_roots: list[str]) -> dict:
        now = int(time.time())
        node_id = str(uuid.uuid4())
        encrypted = self.secrets.encrypt(credentials)
        with self.connect() as db:
            db.execute("""INSERT INTO remote_nodes(
                node_id,name,transport,host,port,username,auth_method,credentials_encrypted,
                mutations_enabled,file_roots_json,compose_roots_json,created_at,updated_at
            ) VALUES(?,?,'ssh',?,?,?,?,?,?,?,?,?,?)""", (
                node_id, name, host, int(port), username, auth_method, encrypted,
                int(mutations_enabled), _json(file_roots), _json(compose_roots), now, now,
            ))
        return self.get_node(node_id)

    def create_enrollment(self, node_name: str, created_by: str, ttl_seconds: int = 900) -> dict:
        token = secrets.token_urlsafe(36)
        enrollment_id = str(uuid.uuid4())
        now = int(time.time())
        expires = now + max(60, min(int(ttl_seconds), 3600))
        with self.connect() as db:
            db.execute("INSERT INTO remote_enrollments(enrollment_id,token_hash,node_name,created_by,created_at,expires_at) VALUES(?,?,?,?,?,?)",
                       (enrollment_id, hashlib.sha256(token.encode()).hexdigest(), node_name, created_by, now, expires))
        return {"enrollment_id": enrollment_id, "token": token, "expires_at": expires}

    def consume_enrollment(self, token: str, *, hostname: str, platform: str, architecture: str,
                           version: str, capabilities: list[str], telemetry: dict | None = None) -> dict:
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        now = int(time.time())
        node_id = str(uuid.uuid4())
        agent_secret = secrets.token_urlsafe(48)
        encrypted = self.secrets.encrypt({"secret": agent_secret})
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM remote_enrollments WHERE token_hash=?", (token_hash,)).fetchone()
            if row is None or row["used_at"] or row["expires_at"] < now:
                db.rollback()
                raise RemoteNodeError("enrollment_invalid", "The enrollment token is invalid, expired or already used", 401)
            used = db.execute("UPDATE remote_enrollments SET used_at=? WHERE enrollment_id=? AND used_at=0", (now, row["enrollment_id"]))
            if used.rowcount != 1:
                db.rollback()
                raise RemoteNodeError("enrollment_already_used", "The enrollment token has already been used", 409)
            db.execute("""INSERT INTO remote_nodes(
                node_id,name,transport,host,port,username,agent_secret_encrypted,agent_version,
                agent_platform,agent_arch,capabilities_json,telemetry_json,status,last_seen_at,
                created_at,updated_at,agent_secret_rotated_at
            ) VALUES(?,?, 'agent', ?, 0, '', ?,?,?,?,?,?,'online',?,?,?,?)""", (
                node_id, row["node_name"], str(hostname)[:120], encrypted, str(version)[:80], str(platform)[:120],
                str(architecture)[:80], _json([str(x)[:80] for x in capabilities[:100]]),
                _json(telemetry or {}), now, now, now, now,
            ))
            db.commit()
        return {"node_id": node_id, "agent_id": node_id, "agent_secret": agent_secret,
                "server_time": now, "heartbeat_seconds": 30, "poll_seconds": 5}

    def get_node(self, node_id: str, *, include_secret: bool = False) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM remote_nodes WHERE node_id=?", (node_id,)).fetchone()
        if row is None:
            return None
        item = dict(row)
        credentials_encrypted = item.pop("credentials_encrypted", "")
        agent_secret_encrypted = item.pop("agent_secret_encrypted", "")
        pending_secret_encrypted = item.pop("pending_agent_secret_encrypted", "")
        item["capabilities"] = _safe_json(item.pop("capabilities_json", "[]"), [])
        item["telemetry"] = _safe_json(item.pop("telemetry_json", "{}"), {})
        item["file_roots"] = _safe_json(item.pop("file_roots_json", "[]"), [])
        item["compose_roots"] = _safe_json(item.pop("compose_roots_json", "[]"), [])
        item["mutations_enabled"] = bool(item["mutations_enabled"])
        item["enabled"] = bool(item["enabled"])
        if include_secret:
            item["credentials"] = self.secrets.decrypt(credentials_encrypted) if credentials_encrypted else {}
            item["agent_secret"] = self.secrets.decrypt(agent_secret_encrypted).get("secret", "") if agent_secret_encrypted else ""
            item["pending_agent_secret"] = self.secrets.decrypt(pending_secret_encrypted).get("secret", "") if pending_secret_encrypted else ""
        else:
            item["credentials_configured"] = bool(credentials_encrypted)
            item["agent_secret_configured"] = bool(agent_secret_encrypted)
            item["pending_agent_secret_expires"] = int(item.get("pending_agent_secret_expires") or 0)
        return item

    def list_nodes(self) -> list[dict]:
        with self.connect() as db:
            rows = db.execute("SELECT node_id FROM remote_nodes ORDER BY created_at DESC").fetchall()
        now = int(time.time())
        result = []
        for row in rows:
            item = self.get_node(row[0])
            if not item:
                continue
            if item["transport"] == "agent" and item["enabled"] and not item["revoked_at"]:
                if now - int(item["last_seen_at"] or 0) > 120:
                    item["status"] = "offline"
            result.append(item)
        return result

    def save_host_key_candidate(self, node_id: str, key_type: str, key_data: bytes, fingerprint: str) -> None:
        now = int(time.time())
        with self.connect() as db:
            cur = db.execute("""UPDATE remote_nodes SET pending_host_key_type=?,pending_host_key_data=?,
                pending_host_key_fingerprint=?,pending_host_key_expires=?,updated_at=? WHERE node_id=? AND transport='ssh'""",
                (key_type, __import__('base64').b64encode(key_data).decode(), fingerprint, now + 300, now, node_id))
            if not cur.rowcount:
                raise RemoteNodeError("node_not_found", "SSH node was not found", 404)

    def trust_host_key(self, node_id: str, expected_fingerprint: str) -> dict:
        now = int(time.time())
        with self.connect() as db:
            row = db.execute("SELECT * FROM remote_nodes WHERE node_id=? AND transport='ssh'", (node_id,)).fetchone()
            if row is None:
                raise RemoteNodeError("node_not_found", "SSH node was not found", 404)
            if not row["pending_host_key_fingerprint"] or row["pending_host_key_expires"] < now:
                raise RemoteNodeError("host_key_candidate_expired", "Probe the SSH host key again before trusting it", 409)
            if not secrets.compare_digest(row["pending_host_key_fingerprint"], expected_fingerprint):
                raise RemoteNodeError("host_key_fingerprint_mismatch", "The entered fingerprint does not match the probed key", 409)
            db.execute("""UPDATE remote_nodes SET host_key_type=pending_host_key_type,host_key_data=pending_host_key_data,
                host_key_fingerprint=pending_host_key_fingerprint,pending_host_key_type='',pending_host_key_data='',
                pending_host_key_fingerprint='',pending_host_key_expires=0,updated_at=? WHERE node_id=?""", (now, node_id))
        return self.get_node(node_id)

    def update_ssh_credentials(self, node_id: str, *, name: str | None = None, username: str | None = None,
                               docker_binary: str | None = None, auth_method: str | None = None, credentials: dict | None = None,
                               mutations_enabled: bool | None = None, file_roots: list[str] | None = None,
                               compose_roots: list[str] | None = None) -> dict:
        current = self.get_node(node_id, include_secret=True)
        if current is None or current["transport"] != "ssh":
            raise RemoteNodeError("node_not_found", "SSH node was not found", 404)
        now = int(time.time())
        creds = current.get("credentials", {}) if credentials is None else credentials
        with self.connect() as db:
            cur = db.execute("""UPDATE remote_nodes SET name=?,username=?,auth_method=?,credentials_encrypted=?,
                mutations_enabled=?,file_roots_json=?,compose_roots_json=?,updated_at=? WHERE node_id=? AND revoked_at=0""", (
                name if name is not None else current["name"],
                username if username is not None else current["username"],
                auth_method if auth_method is not None else current["auth_method"],
                self.secrets.encrypt(creds),
                int(current["mutations_enabled"] if mutations_enabled is None else mutations_enabled),
                _json(current["file_roots"] if file_roots is None else file_roots),
                _json(current["compose_roots"] if compose_roots is None else compose_roots), now, node_id,
            ))
            if cur.rowcount != 1:
                raise RemoteNodeError("node_unavailable", "The SSH node was revoked or changed", 409)
        return self.get_node(node_id)


    def update_agent_node(self, node_id: str, *, name: str | None = None, mutations_enabled: bool | None = None,
                          file_roots: list[str] | None = None, compose_roots: list[str] | None = None) -> dict:
        current = self.get_node(node_id)
        if current is None or current["transport"] != "agent":
            raise RemoteNodeError("agent_not_found", "Agent node was not found", 404)
        now = int(time.time())
        with self.connect() as db:
            cur = db.execute("""UPDATE remote_nodes SET name=?,mutations_enabled=?,file_roots_json=?,compose_roots_json=?,updated_at=?
                WHERE node_id=? AND transport='agent' AND revoked_at=0""", (
                name if name is not None else current["name"],
                int(current["mutations_enabled"] if mutations_enabled is None else mutations_enabled),
                _json(current["file_roots"] if file_roots is None else file_roots),
                _json(current["compose_roots"] if compose_roots is None else compose_roots), now, node_id,
            ))
            if cur.rowcount != 1:
                raise RemoteNodeError("agent_unavailable", "The Agent node was revoked or changed", 409)
        return self.get_node(node_id)

    def set_expiry_warned(self, node_id: str, when: int) -> None:
        with self.connect() as db:
            db.execute("UPDATE remote_nodes SET expiry_warned_at=? WHERE node_id=?", (int(when), node_id))

    # ---- host metrics ---------------------------------------------------
    def add_metrics(self, node_id: str, sample: dict, *, min_gap: int = 25) -> bool:
        at = int(sample.get("at") or time.time())
        fields = ("cpu", "load1", "mem_total", "mem_used", "disk_total", "disk_used", "rx_rate", "tx_rate")
        with self.connect() as db:
            last = db.execute("SELECT MAX(at) FROM remote_node_metrics WHERE node_id=?", (node_id,)).fetchone()[0]
            if last is not None and at - int(last) < min_gap:
                return False
            db.execute(f"INSERT OR REPLACE INTO remote_node_metrics(node_id,at,{','.join(fields)}) VALUES(?,?{',?' * len(fields)})",
                       (node_id, at, *[sample.get(name) for name in fields]))
        return True

    def metrics(self, node_id: str, since: int, limit: int = 3000) -> list[dict]:
        with self.connect() as db:
            rows = db.execute("SELECT * FROM remote_node_metrics WHERE node_id=? AND at>=? ORDER BY at DESC LIMIT ?",
                              (node_id, int(since), int(limit))).fetchall()
        return [dict(row) for row in reversed(rows)]

    def prune_metrics(self, older_than: int) -> int:
        with self.connect() as db:
            return db.execute("DELETE FROM remote_node_metrics WHERE at<?", (int(older_than),)).rowcount

    def set_status(self, node_id: str, status: str, error_code: str = "") -> None:
        with self.connect() as db:
            db.execute("UPDATE remote_nodes SET status=?,last_error_code=?,updated_at=? WHERE node_id=?",
                       (status, error_code[:100], int(time.time()), node_id))

    def heartbeat(self, node_id: str, *, version: str, platform: str, architecture: str,
                  capabilities: list[str], telemetry: dict) -> None:
        now = int(time.time())
        with self.connect() as db:
            cur = db.execute("""UPDATE remote_nodes SET status='online',last_seen_at=?,last_error_code='',
                agent_version=?,agent_platform=?,agent_arch=?,capabilities_json=?,telemetry_json=?,updated_at=?
                WHERE node_id=? AND transport='agent' AND enabled=1 AND revoked_at=0""", (
                now, str(version)[:80], str(platform)[:120], str(architecture)[:80],
                _json([str(x)[:80] for x in capabilities[:100]]), _json(telemetry or {}), now, node_id,
            ))
            if not cur.rowcount:
                raise RemoteNodeError("agent_revoked_or_missing", "The Agent node is revoked or unavailable", 401)

    def agent_secrets(self, node_id: str) -> tuple[str, str]:
        item = self.get_node(node_id, include_secret=True)
        if item is None or item["transport"] != "agent" or item["revoked_at"]:
            raise RemoteNodeError("agent_revoked_or_missing", "The Agent node is revoked or unavailable", 401)
        pending = item.get("pending_agent_secret", "")
        if int(item.get("pending_agent_secret_expires") or 0) < int(time.time()):
            pending = ""
        return item.get("agent_secret", ""), pending

    def promote_pending_agent_secret(self, node_id: str) -> None:
        now = int(time.time())
        with self.connect() as db:
            db.execute("""UPDATE remote_nodes SET agent_secret_encrypted=pending_agent_secret_encrypted,
                pending_agent_secret_encrypted='',pending_agent_secret_expires=0,agent_secret_rotated_at=?,
                expiry_warned_at=0,updated_at=? WHERE node_id=?""",
                (now, now, node_id))

    def set_pending_agent_secret(self, node_id: str, secret: str, ttl_seconds: int = 900) -> int:
        now = int(time.time())
        with self.connect() as db:
            cur = db.execute("""UPDATE remote_nodes SET pending_agent_secret_encrypted=?,pending_agent_secret_expires=?,updated_at=?
                WHERE node_id=? AND transport='agent' AND revoked_at=0""", (
                self.secrets.encrypt({"secret": secret}), now + max(60, min(ttl_seconds, 3600)), now, node_id))
            if not cur.rowcount:
                raise RemoteNodeError("agent_not_found", "Agent node was not found", 404)
        return now + max(60, min(ttl_seconds, 3600))

    def revoke(self, node_id: str) -> bool:
        now = int(time.time())
        with self.connect() as db:
            cur = db.execute("""UPDATE remote_nodes SET enabled=0,revoked_at=?,status='revoked',
                agent_secret_encrypted='',pending_agent_secret_encrypted='',credentials_encrypted='',updated_at=?
                WHERE node_id=?""", (now, now, node_id))
            db.execute("UPDATE remote_agent_jobs SET status='cancelled',finished_at=?,error_code='node_revoked' WHERE node_id=? AND status IN ('queued','running')",
                       (now, node_id))
            return cur.rowcount > 0

    def accept_nonce(self, node_id: str, nonce: str, created_at: int) -> bool:
        now = int(time.time())
        if not nonce or len(nonce) < 16 or len(nonce) > 128:
            return False
        with self.connect() as db:
            db.execute("DELETE FROM remote_agent_nonces WHERE created_at<?", (now - 600,))
            try:
                db.execute("INSERT INTO remote_agent_nonces(node_id,nonce,created_at) VALUES(?,?,?)", (node_id, nonce, created_at))
                return True
            except sqlite3.IntegrityError:
                return False

    def create_agent_job(self, node_id: str, job_type: str, payload: dict, ttl_seconds: int = 60) -> dict:
        now = int(time.time())
        node = self.get_node(node_id)
        if node is None or node["transport"] != "agent" or not node["enabled"] or node["revoked_at"]:
            raise RemoteNodeError("agent_not_available", "The Agent node is unavailable", 404)
        if node["status"] != "online" or now - int(node["last_seen_at"] or 0) > 120:
            raise RemoteNodeError("agent_offline_read_only", "The Agent is offline; remote mutations are disabled", 409)
        if job_type not in set(node.get("capabilities") or []):
            raise RemoteNodeError("agent_capability_unavailable", "The Agent has not advertised this operation capability", 409)
        job_id = str(uuid.uuid4())
        expires = now + max(15, min(ttl_seconds, 120))
        with self.connect() as db:
            # Results are read within seconds; old finished jobs (container lists
            # polled for the home page can be large) would only grow the database.
            db.execute("DELETE FROM remote_agent_jobs WHERE node_id=? AND status NOT IN ('queued','running') AND created_at<?",
                       (node_id, now - JOB_RETENTION_SECONDS))
            db.execute("INSERT INTO remote_agent_jobs(job_id,node_id,job_type,payload_json,status,created_at,expires_at) VALUES(?,?,?,?,'queued',?,?)",
                       (job_id, node_id, job_type, _json(payload), now, expires))
        return {"job_id": job_id, "node_id": node_id, "job_type": job_type, "status": "queued", "expires_at": expires}

    def claim_agent_job(self, node_id: str) -> dict | None:
        now = int(time.time())
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE remote_agent_jobs SET status='expired',finished_at=?,error_code='job_expired' WHERE node_id=? AND status IN ('queued','running') AND expires_at<?",
                       (now, node_id, now))
            row = db.execute("SELECT * FROM remote_agent_jobs WHERE node_id=? AND status='queued' AND expires_at>=? ORDER BY created_at LIMIT 1",
                             (node_id, now)).fetchone()
            if row is None:
                db.commit()
                return None
            db.execute("UPDATE remote_agent_jobs SET status='running',claimed_at=? WHERE job_id=? AND status='queued'", (now, row["job_id"]))
            db.commit()
        item = dict(row)
        item["payload"] = _safe_json(item.pop("payload_json"), {})
        item.pop("result_json", None)
        return item

    def finish_agent_job(self, node_id: str, job_id: str, *, success: bool, result: dict | None, error_code: str = "") -> dict:
        now = int(time.time())
        safe_result = result if isinstance(result, dict) else {}
        encoded = _json(safe_result)
        if len(encoded.encode("utf-8")) > 1_000_000:
            raise RemoteNodeError("agent_result_too_large", "Agent result exceeded the size limit", 413)
        status = "succeeded" if success else "failed"
        with self.connect() as db:
            cur = db.execute("""UPDATE remote_agent_jobs SET status=?,finished_at=?,result_json=?,error_code=?
                WHERE job_id=? AND node_id=? AND status='running' AND expires_at>=?""",
                (status, now, encoded, error_code[:100], job_id, node_id, now))
            if not cur.rowcount:
                raise RemoteNodeError("agent_job_not_running", "The Agent job is no longer active", 409)
        return {"job_id": job_id, "status": status, "finished_at": now}

    def get_agent_job(self, node_id: str, job_id: str) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM remote_agent_jobs WHERE node_id=? AND job_id=?", (node_id, job_id)).fetchone()
        if row is None:
            return None
        item = dict(row)
        item["payload"] = _safe_json(item.pop("payload_json"), {})
        item["result"] = _safe_json(item.pop("result_json"), {})
        return item
