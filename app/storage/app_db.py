from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from app.storage.migration_backup import mark_created

PH = PasswordHasher()
# Checked against when the username is unknown, so the response time does
# not reveal which accounts exist.
_DUMMY_HASH = PH.hash(secrets.token_urlsafe(24))


def _burn_password_check(password: str) -> None:
    try:
        PH.verify(_DUMMY_HASH, password)
    except Exception:
        pass
ROLES = {"viewer", "operator", "admin"}
INITIAL_PASSWORD_NOTE = "initial-admin-password.txt"


class AppDB:
    def __init__(self, path: Path, default_mode: str, initial_user: str, initial_password: str):
        self.path = path
        self.default_mode = default_mode if default_mode in {"lite", "full"} else "lite"
        self.initial_user = initial_user
        self.initial_password = initial_password
        # Set when the first administrator received a generated password.
        self.generated_password: str | None = None
        self._lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists() or self.path.stat().st_size == 0:
            mark_created(self.path)
        self._init()

    @property
    def initial_password_note(self) -> Path:
        return self.path.parent / INITIAL_PASSWORD_NOTE

    def _write_initial_password_note(self, password: str) -> None:
        """Keeps the generated password where the NAS owner can read it if the
        log scrolled away; removed once the password is changed."""
        note = self.initial_password_note
        try:
            note.write_text(
                f"QNAP Monitoring\n"
                f"用户名 / Username: {self.initial_user}\n"
                f"初始密码 / Initial password: {password}\n"
                f"首次登录后必须修改，修改后本文件会自动删除。\n"
                f"You must change it at first sign-in; this file is then deleted.\n",
                encoding="utf-8",
            )
            os.chmod(note, 0o600)
        except OSError:
            pass

    def clear_initial_password_note(self) -> None:
        try:
            self.initial_password_note.unlink(missing_ok=True)
        except OSError:
            pass

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _init(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('viewer','operator','admin')),
                    enabled INTEGER NOT NULL DEFAULT 1,
                    must_change_password INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    last_login_at INTEGER
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    last_seen_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
                CREATE INDEX IF NOT EXISTS idx_sessions_expiry ON sessions(expires_at);
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS user_preferences (
                    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                    payload TEXT NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    username TEXT,
                    action TEXT NOT NULL,
                    detail TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL
                );
                """
            )
            # Additive migration: public session ids and device details for the
            # "signed-in devices" list. token_hash never leaves the server.
            session_columns = {row[1] for row in conn.execute("PRAGMA table_info(sessions)")}
            for name, definition in (("session_id", "TEXT NOT NULL DEFAULT ''"),
                                     ("user_agent", "TEXT NOT NULL DEFAULT ''"),
                                     ("client_address", "TEXT NOT NULL DEFAULT ''"),
                                     ("elevated_until", "INTEGER NOT NULL DEFAULT 0"),
                                     ("display_link_id", "TEXT NOT NULL DEFAULT ''")):
                if name not in session_columns:
                    conn.execute(f"ALTER TABLE sessions ADD COLUMN {name} {definition}")
            conn.execute("UPDATE sessions SET session_id=lower(hex(randomblob(12))) WHERE session_id=''")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_sessions_public ON sessions(session_id)")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS display_links (
                    link_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    token_hash TEXT NOT NULL UNIQUE,
                    created_by TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL,
                    last_used_at INTEGER NOT NULL DEFAULT 0,
                    last_address TEXT NOT NULL DEFAULT ''
                )""")
            now = int(time.time())
            if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
                password = self.initial_password
                if not password:
                    password = self.generated_password = secrets.token_urlsafe(12)
                conn.execute(
                    "INSERT INTO users(username,password_hash,role,enabled,must_change_password,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                    (self.initial_user, PH.hash(password), "admin", 1, 1, now, now),
                )
                if self.generated_password:
                    self._write_initial_password_note(password)
            conn.execute(
                "INSERT OR IGNORE INTO settings(key,value,updated_at) VALUES('mode',?,?)",
                (self.default_mode, now),
            )
            conn.commit()

    def cleanup_sessions(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM sessions WHERE expires_at < ?", (int(time.time()),))
            conn.commit()

    def authenticate(self, username: str, password: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE username=? COLLATE NOCASE", (username,)).fetchone()
            if not row or not row["enabled"]:
                _burn_password_check(password)
                return None
            try:
                PH.verify(row["password_hash"], password)
            except VerifyMismatchError:
                return None
            if PH.check_needs_rehash(row["password_hash"]):
                conn.execute(
                    "UPDATE users SET password_hash=?,updated_at=? WHERE id=?",
                    (PH.hash(password), int(time.time()), row["id"]),
                )
            now = int(time.time())
            conn.execute("UPDATE users SET last_login_at=? WHERE id=?", (now, row["id"]))
            conn.commit()
            return dict(row)

    MAX_SESSIONS_PER_USER = 20

    def create_session(self, user_id: int, ttl_seconds: int, *, user_agent: str = "", client_address: str = "",
                       display_link_id: str = "") -> str:
        raw = secrets.token_urlsafe(48)
        token_hash = hashlib.sha256(raw.encode()).hexdigest()
        now = int(time.time())
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM sessions WHERE user_id=? AND expires_at<?", (user_id, now))
            conn.execute(
                "INSERT INTO sessions(token_hash,user_id,created_at,expires_at,last_seen_at,session_id,user_agent,client_address,display_link_id)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (token_hash, user_id, now, now + ttl_seconds, now, secrets.token_hex(12),
                 str(user_agent or "")[:300], str(client_address or "")[:64], display_link_id),
            )
            # Keep the newest sessions only, so a leaked password cannot pile up logins.
            conn.execute(
                "DELETE FROM sessions WHERE user_id=? AND token_hash NOT IN"
                " (SELECT token_hash FROM sessions WHERE user_id=? ORDER BY created_at DESC, rowid DESC LIMIT ?)",
                (user_id, user_id, self.MAX_SESSIONS_PER_USER),
            )
            conn.commit()
        return raw

    def list_sessions(self, user_id: int, current_token: str | None = None) -> list[dict[str, Any]]:
        current_hash = hashlib.sha256(current_token.encode()).hexdigest() if current_token else ""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT token_hash,session_id,created_at,expires_at,last_seen_at,user_agent,client_address,display_link_id FROM sessions"
                " WHERE user_id=? AND expires_at>=? ORDER BY last_seen_at DESC",
                (user_id, int(time.time())),
            ).fetchall()
        return [{
            "session_id": row["session_id"],
            "created_at": row["created_at"],
            "expires_at": row["expires_at"],
            "last_seen_at": row["last_seen_at"],
            "user_agent": row["user_agent"],
            "client_address": row["client_address"],
            "current": bool(current_hash) and row["token_hash"] == current_hash,
            "display": bool(row["display_link_id"]),
        } for row in rows]

    def verify_password(self, user_id: int, password: str) -> bool:
        """Check a signed-in user's password without touching last_login_at."""
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT password_hash FROM users WHERE id=? AND enabled=1", (user_id,)).fetchone()
        if not row:
            _burn_password_check(password)
            return False
        try:
            return PH.verify(row["password_hash"], password)
        except VerifyMismatchError:
            return False

    def elevate_session(self, raw_token: str | None, seconds: int) -> int:
        """Mark a session as recently re-authenticated, for sensitive actions."""
        if not raw_token:
            return 0
        until = int(time.time()) + max(1, int(seconds))
        token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
        with self._lock, self._connect() as conn:
            changed = conn.execute("UPDATE sessions SET elevated_until=? WHERE token_hash=? AND expires_at>=?",
                                   (until, token_hash, int(time.time()))).rowcount
            conn.commit()
        return until if changed else 0

    def session_elevated_until(self, raw_token: str | None) -> int:
        if not raw_token:
            return 0
        now = int(time.time())
        token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT elevated_until FROM sessions WHERE token_hash=? AND expires_at>=?", (token_hash, now)).fetchone()
        return int(row["elevated_until"]) if row and int(row["elevated_until"]) > now else 0

    def create_display_link(self, name: str, user_id: int, created_by: str) -> tuple[dict[str, Any], str]:
        raw = secrets.token_urlsafe(32)
        link = {"link_id": secrets.token_hex(8), "name": name.strip()[:60], "user_id": user_id,
                "created_by": str(created_by or "")[:64], "created_at": int(time.time())}
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO display_links(link_id,name,user_id,token_hash,created_by,created_at) VALUES(?,?,?,?,?,?)",
                (link["link_id"], link["name"], user_id, hashlib.sha256(raw.encode()).hexdigest(), link["created_by"], link["created_at"]),
            )
            conn.commit()
        return link, raw

    def list_display_links(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT d.link_id,d.name,d.user_id,u.username,d.created_by,d.created_at,d.last_used_at,d.last_address,"
                " (SELECT COUNT(*) FROM sessions s WHERE s.display_link_id=d.link_id AND s.expires_at>=?) AS active_sessions"
                " FROM display_links d JOIN users u ON u.id=d.user_id ORDER BY d.created_at DESC",
                (int(time.time()),),
            ).fetchall()
        return [dict(row) for row in rows]

    def revoke_display_link(self, link_id: str) -> bool:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM sessions WHERE display_link_id=?", (str(link_id),))
            deleted = conn.execute("DELETE FROM display_links WHERE link_id=?", (str(link_id),)).rowcount
            conn.commit()
        return deleted > 0

    def claim_display_link(self, raw_token: str, ttl_seconds: int, *, user_agent: str = "", client_address: str = ""):
        token_hash = hashlib.sha256(str(raw_token).encode()).hexdigest()
        now = int(time.time())
        with self._lock, self._connect() as conn:
            link = conn.execute("SELECT link_id,name,user_id FROM display_links WHERE token_hash=?", (token_hash,)).fetchone()
            if not link:
                return None
            user = conn.execute("SELECT * FROM users WHERE id=? AND enabled=1", (link["user_id"],)).fetchone()
            if not user:
                return None
            conn.execute("UPDATE display_links SET last_used_at=?, last_address=? WHERE link_id=?",
                         (now, str(client_address or "")[:64], link["link_id"]))
            conn.commit()
        session = self.create_session(user["id"], ttl_seconds, user_agent=user_agent, client_address=client_address,
                                      display_link_id=link["link_id"])
        return session, dict(link), dict(user)

    def revoke_session(self, user_id: int, session_id: str) -> bool:
        with self._lock, self._connect() as conn:
            deleted = conn.execute("DELETE FROM sessions WHERE user_id=? AND session_id=?", (user_id, str(session_id))).rowcount
            conn.commit()
        return deleted > 0

    def revoke_sessions(self, user_id: int, keep_token: str | None = None) -> int:
        with self._lock, self._connect() as conn:
            if keep_token:
                keep_hash = hashlib.sha256(keep_token.encode()).hexdigest()
                deleted = conn.execute("DELETE FROM sessions WHERE user_id=? AND token_hash<>? AND display_link_id=''", (user_id, keep_hash)).rowcount
            else:
                deleted = conn.execute("DELETE FROM sessions WHERE user_id=? AND display_link_id=''", (user_id,)).rowcount
            conn.commit()
        return deleted

    def user_from_session(self, raw_token: str | None) -> dict[str, Any] | None:
        if not raw_token:
            return None
        token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
        now = int(time.time())
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT u.*, s.display_link_id AS display_link_id FROM sessions s
                JOIN users u ON u.id=s.user_id
                WHERE s.token_hash=? AND s.expires_at>=? AND u.enabled=1
                """,
                (token_hash, now),
            ).fetchone()
            if not row:
                return None
            conn.execute("UPDATE sessions SET last_seen_at=? WHERE token_hash=?", (now, token_hash))
            conn.commit()
            return dict(row)

    def delete_session(self, raw_token: str | None) -> None:
        if not raw_token:
            return
        token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash,))
            conn.commit()

    def get_setting(self, key: str, default: str = "") -> str:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            return row[0] if row else default

    def set_setting(self, key: str, value: str) -> None:
        now = int(time.time())
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO settings(key,value,updated_at) VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
                (key, value, now),
            )
            conn.commit()


    def get_user_preferences(self, user_id: int) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT payload,updated_at FROM user_preferences WHERE user_id=?",
                (user_id,),
            ).fetchone()
            if not row:
                return {"preferences": {}, "updated_at": 0, "configured": False}
            try:
                payload = json.loads(row["payload"])
            except (TypeError, json.JSONDecodeError):
                payload = {}
            if not isinstance(payload, dict):
                payload = {}
            return {
                "preferences": payload,
                "updated_at": int(row["updated_at"] or 0),
                "configured": True,
            }

    def set_user_preferences(self, user_id: int, preferences: dict[str, Any]) -> dict[str, Any]:
        payload = json.dumps(preferences, ensure_ascii=False, separators=(",", ":"))
        if len(payload.encode("utf-8")) > 65536:
            raise ValueError("appearance preferences exceed 64 KiB")
        with self._lock, self._connect() as conn:
            previous = conn.execute("SELECT updated_at FROM user_preferences WHERE user_id=?", (user_id,)).fetchone()
            now = max(int(time.time()), (int(previous[0]) + 1) if previous else 0)
            conn.execute(
                """
                INSERT INTO user_preferences(user_id,payload,updated_at)
                VALUES(?,?,?)
                ON CONFLICT(user_id) DO UPDATE SET
                    payload=excluded.payload,
                    updated_at=excluded.updated_at
                """,
                (user_id, payload, now),
            )
            conn.commit()
        return {"preferences": preferences, "updated_at": now, "configured": True}

    def list_users(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT id,username,role,enabled,must_change_password,created_at,updated_at,last_login_at FROM users ORDER BY username COLLATE NOCASE"
            ).fetchall()
            return [dict(row) for row in rows]

    def create_user(self, username: str, password: str, role: str) -> dict[str, Any]:
        if role not in ROLES:
            raise ValueError("invalid role")
        now = int(time.time())
        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                "INSERT INTO users(username,password_hash,role,enabled,must_change_password,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                (username.strip(), PH.hash(password), role, 1, 1, now, now),
            )
            conn.commit()
            user_id = cursor.lastrowid
        return self.get_user(user_id)

    def get_user(self, user_id: int) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT id,username,role,enabled,must_change_password,created_at,updated_at,last_login_at FROM users WHERE id=?",
                (user_id,),
            ).fetchone()
            if not row:
                raise KeyError(user_id)
            return dict(row)

    def update_user(self, user_id: int, role: str | None = None, enabled: bool | None = None) -> dict[str, Any]:
        if role is not None and role not in ROLES:
            raise ValueError("invalid role")
        with self._lock, self._connect() as conn:
            current = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            if not current:
                raise KeyError(user_id)
            removes_admin = current["role"] == "admin" and (role not in (None, "admin") or enabled is False)
            if removes_admin:
                admins = conn.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND enabled=1").fetchone()[0]
                if admins <= 1:
                    raise ValueError("cannot disable or demote the last enabled admin")
            updates: list[str] = []
            values: list[Any] = []
            if role is not None:
                updates.append("role=?")
                values.append(role)
            if enabled is not None:
                updates.append("enabled=?")
                values.append(1 if enabled else 0)
            if updates:
                updates.append("updated_at=?")
                values.append(int(time.time()))
                values.append(user_id)
                conn.execute(f"UPDATE users SET {','.join(updates)} WHERE id=?", values)
                if enabled is False:
                    conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
                conn.commit()
        return self.get_user(user_id)

    def set_password(self, user_id: int, password: str, must_change: bool = False) -> None:
        now = int(time.time())
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE users SET password_hash=?,must_change_password=?,updated_at=? WHERE id=?",
                (PH.hash(password), 1 if must_change else 0, now, user_id),
            )
            conn.execute("DELETE FROM sessions WHERE user_id=? AND display_link_id=''", (user_id,))
            conn.commit()

    def delete_user(self, user_id: int) -> None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT role FROM users WHERE id=?", (user_id,)).fetchone()
            if not row:
                return
            if row["role"] == "admin":
                admins = conn.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND enabled=1").fetchone()[0]
                if admins <= 1:
                    raise ValueError("cannot delete the last enabled admin")
            conn.execute("DELETE FROM users WHERE id=?", (user_id,))
            conn.commit()

    def list_audit(self, *, before: int | None = None, limit: int = 100, failures_only: bool = False) -> list[dict[str, Any]]:
        query = "SELECT id,user_id,username,action,detail,created_at FROM audit_logs WHERE id<?"
        if failures_only:
            query += " AND (action LIKE '%_failed' OR action LIKE '%_rejected')"
        with self._lock, self._connect() as conn:
            rows = conn.execute(query + " ORDER BY id DESC LIMIT ?", (before or 2**63 - 1, max(1, min(int(limit), 500)))).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            try:
                item["detail"] = json.loads(item["detail"]) if item["detail"].startswith("{") else item["detail"]
            except ValueError:
                pass
            items.append(item)
        return items

    def audit(self, user: dict[str, Any] | None, action: str, detail: dict[str, Any] | str | None = None) -> None:
        if isinstance(detail, dict):
            detail_text = json.dumps(detail, ensure_ascii=False, separators=(",", ":"))
        else:
            detail_text = detail or ""
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO audit_logs(user_id,username,action,detail,created_at) VALUES(?,?,?,?,?)",
                (
                    user.get("id") if user else None,
                    user.get("username") if user else None,
                    action,
                    detail_text,
                    int(time.time()),
                ),
            )
            conn.commit()
