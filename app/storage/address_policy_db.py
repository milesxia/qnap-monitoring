from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import os
import sqlite3
import stat
import threading
from contextlib import contextmanager
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken


class AddressPolicyError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}


def _now() -> int:
    return int(time.time())


def _host(value: Any, field: str = "internal_host") -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise AddressPolicyError("invalid_" + field, field + " must be text", 422)
    text = value.strip()
    if not text:
        return None
    if len(text) > 253 or any(ch in text for ch in "/?#@\\") or any(ord(ch) < 33 for ch in text):
        raise AddressPolicyError("invalid_" + field, field + " must be a host or IP address without a URL path", 422)
    candidate = text[1:-1] if text.startswith("[") and text.endswith("]") else text
    try:
        ipaddress.ip_address(candidate)
        return candidate
    except ValueError:
        pass
    try:
        ascii_host = candidate.encode("idna").decode("ascii").lower().rstrip(".")
    except UnicodeError as exc:
        raise AddressPolicyError("invalid_" + field, field + " is not a valid hostname", 422) from exc
    if not ascii_host or len(ascii_host) > 253:
        raise AddressPolicyError("invalid_" + field, field + " is not a valid hostname", 422)
    labels = ascii_host.split(".")
    if any(not label or len(label) > 63 or label.startswith("-") or label.endswith("-") or not all(ch.isalnum() or ch == "-" for ch in label) for label in labels):
        raise AddressPolicyError("invalid_" + field, field + " is not a valid hostname", 422)
    return ascii_host


def _base_url(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise AddressPolicyError("invalid_external_base_url", "external_base_url must be text", 422)
    text = value.strip()
    if not text:
        return None
    if len(text) > 2048:
        raise AddressPolicyError("invalid_external_base_url", "external_base_url exceeds 2048 characters", 422)
    try:
        parsed = urlsplit(text)
        port = parsed.port
    except ValueError as exc:
        raise AddressPolicyError("invalid_external_base_url", "external_base_url is not a valid HTTP(S) URL", 422) from exc
    if port == 0:
        raise AddressPolicyError("invalid_external_base_url", "external_base_url port must be between 1 and 65535", 422)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname or parsed.username is not None or parsed.password is not None:
        raise AddressPolicyError("invalid_external_base_url", "external_base_url must be HTTP(S), include a host, and contain no embedded credentials", 422)
    _host(parsed.hostname, "external_base_url")
    if parsed.fragment:
        raise AddressPolicyError("invalid_external_base_url", "external_base_url must not contain a fragment", 422)
    return text


def _cidrs(value: Any, field: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > 100:
        raise AddressPolicyError("invalid_" + field, field + " must be a list containing at most 100 CIDRs", 422)
    result: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise AddressPolicyError("invalid_" + field, field + " entries must be text", 422)
        try:
            network = ipaddress.ip_network(item.strip(), strict=False)
        except ValueError as exc:
            raise AddressPolicyError("invalid_" + field, field + " contains an invalid CIDR", 422) from exc
        normalized = str(network)
        if normalized not in result:
            result.append(normalized)
    return result


class AddressPolicyStore:
    """Additive SQLite store for address policies and encrypted Lucky credentials."""

    def __init__(self, path: Path | str, *, key_material: str | bytes | None = None, key_path: Path | str | None = None):
        self.path = Path(path)
        self._lock = threading.RLock()
        self.key_path = Path(key_path) if key_path is not None else self.path.with_name("navigation.key")
        self._fernet = self._build_fernet(key_material)
        self.initialize()

    def _build_fernet(self, key_material: str | bytes | None) -> Fernet:
        if key_material is None:
            env_value = os.environ.get("QNAP_NAVIGATION_ENCRYPTION_KEY", "")
            key_material = env_value if env_value.strip() else None
        if key_material is not None:
            raw = key_material.encode("utf-8") if isinstance(key_material, str) else key_material
            if not raw:
                raise AddressPolicyError("invalid_encryption_key", "Navigation encryption key cannot be empty", 500)
            derived = hashlib.sha256(b"qnap-monitoring-navigation-v1:" + raw).digest()
            return Fernet(base64.urlsafe_b64encode(derived))

        self.key_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            info = self.key_path.lstat()
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                raise AddressPolicyError("unsafe_encryption_key_file", "Navigation key path must be a regular file", 500)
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
                    raise AddressPolicyError("unsafe_encryption_key_file", "Navigation key path must be a regular file", 500)
                if stat.S_IMODE(info.st_mode) != 0o600:
                    os.chmod(self.key_path, 0o600)
                key = self.key_path.read_bytes()
        try:
            return Fernet(key)
        except Exception as exc:
            raise AddressPolicyError("invalid_encryption_key_file", "Navigation key file is invalid; re-enter the Lucky token after restoring the key", 500) from exc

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

    def initialize(self) -> None:
        with self._lock, self._connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS navigation_address_schema_version (
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                    version INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS navigation_address_policies (
                    node_id TEXT PRIMARY KEY,
                    mode TEXT NOT NULL DEFAULT 'auto',
                    internal_host TEXT,
                    internal_scheme TEXT NOT NULL DEFAULT 'http',
                    internal_cidrs_json TEXT NOT NULL DEFAULT '[]',
                    trusted_proxy_cidrs_json TEXT NOT NULL DEFAULT '[]',
                    external_base_url TEXT,
                    lucky_enabled INTEGER NOT NULL DEFAULT 0,
                    lucky_base_url TEXT,
                    lucky_token_enc TEXT,
                    lucky_sync_interval_seconds INTEGER NOT NULL DEFAULT 30,
                    lucky_last_sync_at INTEGER NOT NULL DEFAULT 0,
                    lucky_last_sync_status TEXT NOT NULL DEFAULT 'not_configured',
                    lucky_last_sync_error TEXT,
                    updated_at INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS navigation_lucky_rules (
                    rule_key TEXT NOT NULL,
                    proxy_key TEXT NOT NULL,
                    domain TEXT NOT NULL,
                    rule_name TEXT NOT NULL DEFAULT '',
                    url TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 0,
                    synced_at INTEGER NOT NULL,
                    PRIMARY KEY(rule_key, proxy_key, domain)
                );
                CREATE INDEX IF NOT EXISTS idx_navigation_lucky_rules_enabled ON navigation_lucky_rules(enabled, domain);
                CREATE TABLE IF NOT EXISTS navigation_lucky_mappings (
                    card_id TEXT PRIMARY KEY,
                    node_id TEXT NOT NULL DEFAULT 'local',
                    rule_key TEXT NOT NULL,
                    proxy_key TEXT NOT NULL,
                    domain TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                """
            )
            conn.execute(
                "INSERT INTO navigation_address_schema_version(singleton,version,updated_at) VALUES(1,1,?) "
                "ON CONFLICT(singleton) DO UPDATE SET version=MAX(navigation_address_schema_version.version,1), updated_at=excluded.updated_at",
                (_now(),),
            )
            conn.commit()

    def get_policy(self, node_id: str = "local") -> dict[str, Any]:
        if node_id != "local":
            raise AddressPolicyError("unsupported_address_node", "Only the local node is available until Agent support is enabled", 422)
        with self._lock, self._connection() as conn:
            row = conn.execute("SELECT * FROM navigation_address_policies WHERE node_id=?", (node_id,)).fetchone()
        if row is None:
            return {
                "node_id": node_id,
                "mode": "auto",
                "internal_host": None,
                "internal_scheme": "http",
                "internal_cidrs": [],
                "trusted_proxy_cidrs": [],
                "external_base_url": None,
                "lucky_enabled": False,
                "lucky_base_url": None,
                "lucky_token_configured": False,
                "lucky_sync_interval_seconds": 30,
                "lucky_last_sync_at": 0,
                "lucky_last_sync_status": "not_configured",
                "lucky_last_sync_error": None,
                "updated_at": 0,
            }
        return {
            "node_id": row["node_id"],
            "mode": row["mode"],
            "internal_host": row["internal_host"],
            "internal_scheme": row["internal_scheme"],
            "internal_cidrs": self._decode_list(row["internal_cidrs_json"]),
            "trusted_proxy_cidrs": self._decode_list(row["trusted_proxy_cidrs_json"]),
            "external_base_url": row["external_base_url"],
            "lucky_enabled": bool(row["lucky_enabled"]),
            "lucky_base_url": row["lucky_base_url"],
            "lucky_token_configured": bool(row["lucky_token_enc"]),
            "lucky_sync_interval_seconds": int(row["lucky_sync_interval_seconds"]),
            "lucky_last_sync_at": int(row["lucky_last_sync_at"]),
            "lucky_last_sync_status": row["lucky_last_sync_status"],
            "lucky_last_sync_error": row["lucky_last_sync_error"],
            "updated_at": int(row["updated_at"]),
        }

    @staticmethod
    def _decode_list(value: str | None) -> list[str]:
        try:
            result = json.loads(value or "[]")
        except (TypeError, json.JSONDecodeError):
            return []
        return result if isinstance(result, list) and all(isinstance(item, str) for item in result) else []

    def update_policy(self, node_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        if node_id != "local":
            raise AddressPolicyError("unsupported_address_node", "Only the local node is available until Agent support is enabled", 422)
        allowed = {
            "mode", "internal_host", "internal_scheme", "internal_cidrs", "trusted_proxy_cidrs",
            "external_base_url", "lucky_enabled", "lucky_base_url", "lucky_token",
            "clear_lucky_token", "lucky_sync_interval_seconds",
        }
        unknown = set(changes) - allowed
        if unknown:
            raise AddressPolicyError("unsupported_address_policy_fields", "Unsupported address policy fields", 422, {"fields": sorted(unknown)})
        current = self.get_policy(node_id)
        values: dict[str, Any] = {
            "mode": current["mode"],
            "internal_host": current["internal_host"],
            "internal_scheme": current["internal_scheme"],
            "internal_cidrs_json": json.dumps(current["internal_cidrs"], separators=(",", ":")),
            "trusted_proxy_cidrs_json": json.dumps(current["trusted_proxy_cidrs"], separators=(",", ":")),
            "external_base_url": current["external_base_url"],
            "lucky_enabled": 1 if current["lucky_enabled"] else 0,
            "lucky_base_url": current["lucky_base_url"],
            "lucky_token_enc": None,
            "lucky_sync_interval_seconds": current["lucky_sync_interval_seconds"],
        }
        with self._lock, self._connection() as conn:
            row = conn.execute("SELECT lucky_token_enc FROM navigation_address_policies WHERE node_id=?", (node_id,)).fetchone()
            if row is not None:
                values["lucky_token_enc"] = row["lucky_token_enc"]

            if "mode" in changes:
                if changes["mode"] not in {"auto", "internal", "external"}:
                    raise AddressPolicyError("invalid_address_mode", "mode must be auto, internal, or external", 422)
                values["mode"] = changes["mode"]
            if "internal_host" in changes:
                values["internal_host"] = _host(changes["internal_host"])
            if "internal_scheme" in changes:
                scheme = str(changes["internal_scheme"] or "").lower()
                if scheme not in {"http", "https"}:
                    raise AddressPolicyError("invalid_internal_scheme", "internal_scheme must be http or https", 422)
                values["internal_scheme"] = scheme
            if "internal_cidrs" in changes:
                values["internal_cidrs_json"] = json.dumps(_cidrs(changes["internal_cidrs"], "internal_cidrs"), separators=(",", ":"))
            if "trusted_proxy_cidrs" in changes:
                values["trusted_proxy_cidrs_json"] = json.dumps(_cidrs(changes["trusted_proxy_cidrs"], "trusted_proxy_cidrs"), separators=(",", ":"))
            if "external_base_url" in changes:
                values["external_base_url"] = _base_url(changes["external_base_url"])
            if "lucky_enabled" in changes:
                values["lucky_enabled"] = 1 if bool(changes["lucky_enabled"]) else 0
            if "lucky_base_url" in changes:
                values["lucky_base_url"] = self.validate_lucky_base_url(changes["lucky_base_url"])
            if "lucky_sync_interval_seconds" in changes:
                try:
                    interval = int(changes["lucky_sync_interval_seconds"])
                except (TypeError, ValueError) as exc:
                    raise AddressPolicyError("invalid_lucky_sync_interval", "Lucky sync interval must be an integer", 422) from exc
                if not 30 <= interval <= 86400:
                    raise AddressPolicyError("invalid_lucky_sync_interval", "Lucky sync interval must be between 30 and 86400 seconds", 422)
                values["lucky_sync_interval_seconds"] = interval
            if changes.get("clear_lucky_token"):
                values["lucky_token_enc"] = None
            elif "lucky_token" in changes and changes["lucky_token"] is not None:
                token = changes["lucky_token"]
                if not isinstance(token, str) or len(token.strip()) > 4096:
                    raise AddressPolicyError("invalid_lucky_token", "Lucky OpenToken must be text and at most 4096 characters", 422)
                if token.strip():
                    values["lucky_token_enc"] = self._fernet.encrypt(token.strip().encode("utf-8")).decode("ascii")

            now = _now()
            conn.execute(
                """INSERT INTO navigation_address_policies(
                    node_id,mode,internal_host,internal_scheme,internal_cidrs_json,trusted_proxy_cidrs_json,
                    external_base_url,lucky_enabled,lucky_base_url,lucky_token_enc,lucky_sync_interval_seconds,
                    lucky_last_sync_at,lucky_last_sync_status,lucky_last_sync_error,updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,0,'not_synced',NULL,?)
                ON CONFLICT(node_id) DO UPDATE SET
                    mode=excluded.mode, internal_host=excluded.internal_host, internal_scheme=excluded.internal_scheme,
                    internal_cidrs_json=excluded.internal_cidrs_json, trusted_proxy_cidrs_json=excluded.trusted_proxy_cidrs_json,
                    external_base_url=excluded.external_base_url, lucky_enabled=excluded.lucky_enabled,
                    lucky_base_url=excluded.lucky_base_url, lucky_token_enc=excluded.lucky_token_enc,
                    lucky_sync_interval_seconds=excluded.lucky_sync_interval_seconds, updated_at=excluded.updated_at""",
                (node_id, values["mode"], values["internal_host"], values["internal_scheme"], values["internal_cidrs_json"],
                 values["trusted_proxy_cidrs_json"], values["external_base_url"], values["lucky_enabled"], values["lucky_base_url"],
                 values["lucky_token_enc"], values["lucky_sync_interval_seconds"], now),
            )
            conn.commit()
        return self.get_policy(node_id)

    @staticmethod
    def validate_lucky_base_url(value: Any) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise AddressPolicyError("invalid_lucky_base_url", "Lucky base URL must be text", 422)
        text = value.strip().rstrip("/")
        if not text:
            return None
        if len(text) > 1024:
            raise AddressPolicyError("invalid_lucky_base_url", "Lucky base URL exceeds 1024 characters", 422)
        try:
            parsed = urlsplit(text)
            port = parsed.port
        except ValueError as exc:
            raise AddressPolicyError("invalid_lucky_base_url", "Lucky base URL is invalid", 422) from exc
        if port == 0:
            raise AddressPolicyError("invalid_lucky_base_url", "Lucky base URL port must be between 1 and 65535", 422)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname or parsed.username is not None or parsed.password is not None:
            raise AddressPolicyError("invalid_lucky_base_url", "Lucky base URL must be HTTP(S), include a host, and contain no embedded credentials", 422)
        normalized_host = _host(parsed.hostname, "lucky_base_url") or ""
        if parsed.scheme.lower() == "http":
            try:
                ip = ipaddress.ip_address(normalized_host)
                local_target = ip.is_private or ip.is_loopback or ip.is_link_local
            except ValueError:
                local_target = normalized_host == "localhost" or "." not in normalized_host or normalized_host.endswith((".local", ".lan", ".home", ".internal", ".home.arpa", ".test"))
            if not local_target:
                raise AddressPolicyError("lucky_https_required", "Use HTTPS for non-local Lucky endpoints because OpenToken is a credential", 422)
        if parsed.query or parsed.fragment:
            raise AddressPolicyError("invalid_lucky_base_url", "Lucky base URL must not contain a query or fragment", 422)
        return text

    def get_lucky_token(self, node_id: str = "local") -> str | None:
        with self._lock, self._connection() as conn:
            row = conn.execute("SELECT lucky_token_enc FROM navigation_address_policies WHERE node_id=?", (node_id,)).fetchone()
        if row is None or not row["lucky_token_enc"]:
            return None
        try:
            return self._fernet.decrypt(row["lucky_token_enc"].encode("ascii")).decode("utf-8")
        except (InvalidToken, UnicodeDecodeError) as exc:
            raise AddressPolicyError("lucky_token_decryption_failed", "Lucky token cannot be decrypted; re-enter the token or restore navigation.key", 500) from exc

    def claim_sync(self, node_id: str = "local") -> int:
        now = _now()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT lucky_sync_interval_seconds,lucky_last_sync_at FROM navigation_address_policies WHERE node_id=?", (node_id,)).fetchone()
                if row is None:
                    raise AddressPolicyError("address_policy_not_configured", "Configure the address policy and Lucky connection first", 409)
                interval = int(row["lucky_sync_interval_seconds"])
                last = int(row["lucky_last_sync_at"])
                retry_after = max(0, interval - (now - last))
                if last and retry_after > 0:
                    raise AddressPolicyError("lucky_sync_rate_limited", "Lucky synchronization is rate limited", 429, {"retry_after": retry_after})
                conn.execute("UPDATE navigation_address_policies SET lucky_last_sync_at=?,lucky_last_sync_status='syncing',lucky_last_sync_error=NULL,updated_at=? WHERE node_id=?", (now, now, node_id))
                conn.commit()
                return now
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def set_sync_result(self, status: str, error: str | None = None, node_id: str = "local") -> None:
        safe_status = status[:40]
        safe_error = (error or "")[:160] or None
        with self._lock, self._connection() as conn:
            conn.execute("UPDATE navigation_address_policies SET lucky_last_sync_status=?,lucky_last_sync_error=?,updated_at=? WHERE node_id=?", (safe_status, safe_error, _now(), node_id))
            conn.commit()

    def replace_lucky_rules(self, rules: list[dict[str, Any]], node_id: str = "local") -> None:
        now = _now()
        with self._lock, self._connection() as conn:
            conn.execute("DELETE FROM navigation_lucky_rules")
            for rule in rules:
                conn.execute(
                    "INSERT OR REPLACE INTO navigation_lucky_rules(rule_key,proxy_key,domain,rule_name,url,enabled,synced_at) VALUES(?,?,?,?,?,?,?)",
                    (rule["rule_key"], rule["proxy_key"], rule["domain"], rule.get("rule_name", "")[:120], rule["url"], 1 if rule.get("enabled") else 0, now),
                )
            conn.commit()

    def list_lucky_rules(self, enabled_only: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM navigation_lucky_rules"
        if enabled_only:
            sql += " WHERE enabled=1"
        sql += " ORDER BY rule_name COLLATE NOCASE,domain COLLATE NOCASE"
        with self._lock, self._connection() as conn:
            rows = conn.execute(sql).fetchall()
        return [{"rule_key": row["rule_key"], "proxy_key": row["proxy_key"], "domain": row["domain"], "rule_name": row["rule_name"], "url": row["url"], "enabled": bool(row["enabled"]), "synced_at": int(row["synced_at"])} for row in rows]

    def get_lucky_rule(self, rule_key: str, proxy_key: str, domain: str) -> dict[str, Any] | None:
        with self._lock, self._connection() as conn:
            row = conn.execute("SELECT * FROM navigation_lucky_rules WHERE rule_key=? AND proxy_key=? AND domain=?", (rule_key, proxy_key, domain)).fetchone()
        if row is None:
            return None
        return {"rule_key": row["rule_key"], "proxy_key": row["proxy_key"], "domain": row["domain"], "rule_name": row["rule_name"], "url": row["url"], "enabled": bool(row["enabled"]), "synced_at": int(row["synced_at"])}

    def set_mapping(self, card_id: str, rule_key: str, proxy_key: str, domain: str, node_id: str = "local") -> dict[str, Any]:
        if node_id != "local":
            raise AddressPolicyError("unsupported_address_node", "Only the local node is available until Agent node support is enabled", 422)
        for field, value in (("card_id", card_id), ("rule_key", rule_key), ("proxy_key", proxy_key), ("domain", domain)):
            if not isinstance(value, str) or not value.strip() or len(value) > 255 or any(ord(ch) < 32 for ch in value):
                raise AddressPolicyError("invalid_" + field, field + " is invalid", 422)
        with self._lock, self._connection() as conn:
            if conn.execute("SELECT 1 FROM navigation_cards WHERE card_id=?", (card_id,)).fetchone() is None:
                raise AddressPolicyError("card_not_found", "Navigation card was not found", 404)
            now = _now()
            conn.execute(
                "INSERT INTO navigation_lucky_mappings(card_id,node_id,rule_key,proxy_key,domain,created_at,updated_at) VALUES(?,?,?,?,?,?,?) "
                "ON CONFLICT(card_id) DO UPDATE SET node_id=excluded.node_id,rule_key=excluded.rule_key,proxy_key=excluded.proxy_key,domain=excluded.domain,updated_at=excluded.updated_at",
                (card_id, node_id, rule_key.strip(), proxy_key.strip(), domain.strip().lower(), now, now),
            )
            conn.commit()
        return self.get_mapping(card_id) or {}

    def get_mapping(self, card_id: str) -> dict[str, Any] | None:
        with self._lock, self._connection() as conn:
            row = conn.execute("SELECT * FROM navigation_lucky_mappings WHERE card_id=?", (card_id,)).fetchone()
        if row is None:
            return None
        return {"card_id": row["card_id"], "node_id": row["node_id"], "rule_key": row["rule_key"], "proxy_key": row["proxy_key"], "domain": row["domain"], "created_at": int(row["created_at"]), "updated_at": int(row["updated_at"])}

    def list_mappings(self) -> list[dict[str, Any]]:
        with self._lock, self._connection() as conn:
            rows = conn.execute("SELECT * FROM navigation_lucky_mappings ORDER BY created_at").fetchall()
        return [{"card_id": row["card_id"], "node_id": row["node_id"], "rule_key": row["rule_key"], "proxy_key": row["proxy_key"], "domain": row["domain"], "created_at": int(row["created_at"]), "updated_at": int(row["updated_at"])} for row in rows]

    def delete_mapping(self, card_id: str) -> bool:
        with self._lock, self._connection() as conn:
            cursor = conn.execute("DELETE FROM navigation_lucky_mappings WHERE card_id=?", (card_id,))
            conn.commit()
        return cursor.rowcount > 0
