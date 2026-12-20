from __future__ import annotations

import json
import re
from contextlib import contextmanager
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlsplit


MAX_JSON_BYTES = 16 * 1024
MAX_TITLE = 120
MAX_GROUP_NAME = 64
MAX_ICON_REF = 512
MAX_URL = 2048


_REMOTE_NODE_PROVIDER = None


def register_remote_nodes(provider) -> None:
    """Let container cards belong to registered remote nodes (SSH or Agent).
    ``provider`` returns the set of known remote node ids."""
    global _REMOTE_NODE_PROVIDER
    _REMOTE_NODE_PROVIDER = provider


def _known_remote_node(node_id: str) -> bool:
    if _REMOTE_NODE_PROVIDER is None:
        return False
    try:
        return node_id in set(_REMOTE_NODE_PROVIDER())
    except Exception:
        return False


class NavigationError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}


def _now() -> int:
    return int(time.time())


def _bounded_text(value: Any, field: str, maximum: int, *, required: bool = False) -> str | None:
    if value is None:
        if required:
            raise NavigationError("invalid_" + field, f"{field} is required", 422)
        return None
    if not isinstance(value, str):
        raise NavigationError("invalid_" + field, f"{field} must be text", 422)
    result = value.strip()
    if required and not result:
        raise NavigationError("invalid_" + field, f"{field} cannot be empty", 422)
    if len(result) > maximum:
        raise NavigationError("invalid_" + field, f"{field} exceeds {maximum} characters", 422)
    if any(ord(ch) < 32 for ch in result):
        raise NavigationError("invalid_" + field, f"{field} contains control characters", 422)
    return result


def validate_http_url(value: Any, field: str = "url") -> str | None:
    text = _bounded_text(value, field, MAX_URL)
    if not text:
        return None
    try:
        parsed = urlsplit(text)
        _ = parsed.port
    except ValueError as exc:
        raise NavigationError("invalid_" + field, f"{field} is not a valid HTTP(S) URL", 422) from exc
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise NavigationError("invalid_" + field, f"{field} must use http:// or https:// and include a host", 422)
    if parsed.username is not None or parsed.password is not None:
        raise NavigationError("invalid_" + field, f"{field} must not contain embedded credentials", 422)
    return text


def _contains_sensitive_key(value: Any) -> bool:
    if isinstance(value, dict):
        for key, child in value.items():
            normalized = str(key).lower().replace("-", "_")
            if any(token in normalized for token in ("password", "passwd", "secret", "token", "api_key", "authorization", "cookie")):
                return True
            if _contains_sensitive_key(child):
                return True
    elif isinstance(value, list):
        return any(_contains_sensitive_key(item) for item in value)
    return False


def _safe_url_source(value: Any) -> str:
    if value not in {"manual", "auto", "lucky"}:
        raise NavigationError("invalid_url_source", "url_source must be manual, auto, or lucky", 422)
    return value


def _safe_icon_ref(value: Any) -> str | None:
    text = _bounded_text(value, "icon_ref", MAX_ICON_REF)
    if not text:
        return None
    if text.lower().startswith(("http://", "https://")):
        return validate_http_url(text, "icon_ref")
    if not re.fullmatch(r"[A-Za-z0-9._:/-]+", text):
        raise NavigationError("invalid_icon_ref", "icon_ref must be a safe icon identifier or HTTP(S) URL", 422)
    if ".." in text.split("/"):
        raise NavigationError("invalid_icon_ref", "icon_ref must not contain path traversal", 422)
    return text


def validate_icon_ref(value: Any) -> str | None:
    return _safe_icon_ref(value)


def _json_object(value: Any, field: str, maximum: int = MAX_JSON_BYTES) -> str:
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise NavigationError("invalid_" + field, f"{field} must be an object", 422)
    if field == "settings" and _contains_sensitive_key(value):
        raise NavigationError("sensitive_navigation_setting", "Secrets and credentials must not be stored in navigation settings", 422)
    try:
        encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise NavigationError("invalid_" + field, f"{field} is not JSON serializable", 422) from exc
    if len(encoded.encode("utf-8")) > maximum:
        raise NavigationError("invalid_" + field, f"{field} exceeds {maximum} bytes", 422)
    return encoded


def _decode_object(value: str | None) -> dict[str, Any]:
    try:
        result = json.loads(value or "{}")
    except (TypeError, json.JSONDecodeError):
        return {}
    return result if isinstance(result, dict) else {}


class NavigationStore:
    """Additive SQLite store for navigation metadata; never touches Docker resources."""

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
                """CREATE TABLE IF NOT EXISTS navigation_schema_version (
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                    version INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                )"""
            )
            conn.execute(
                """CREATE TABLE IF NOT EXISTS navigation_groups (
                    group_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL COLLATE NOCASE UNIQUE,
                    sort_order INTEGER NOT NULL DEFAULT 0,
                    visibility INTEGER NOT NULL DEFAULT 1,
                    created_at INTEGER NOT NULL DEFAULT 0,
                    updated_at INTEGER NOT NULL DEFAULT 0
                )"""
            )
            conn.execute(
                """CREATE TABLE IF NOT EXISTS navigation_cards (
                    card_id TEXT PRIMARY KEY,
                    node_id TEXT NOT NULL DEFAULT 'local',
                    container_id TEXT,
                    card_type TEXT NOT NULL DEFAULT 'custom' CHECK(card_type IN ('container','custom')),
                    title TEXT NOT NULL DEFAULT '',
                    group_id TEXT,
                    icon_ref TEXT,
                    internal_url TEXT,
                    external_url TEXT,
                    url_source TEXT NOT NULL DEFAULT 'manual' CHECK(url_source IN ('manual','auto','lucky')),
                    manual_lock INTEGER NOT NULL DEFAULT 0,
                    hidden INTEGER NOT NULL DEFAULT 0,
                    sort_order INTEGER NOT NULL DEFAULT 0,
                    desktop_layout_json TEXT NOT NULL DEFAULT '{}',
                    mobile_layout_json TEXT NOT NULL DEFAULT '{}',
                    settings_json TEXT NOT NULL DEFAULT '{}',
                    created_at INTEGER NOT NULL DEFAULT 0,
                    updated_at INTEGER NOT NULL DEFAULT 0,
                    FOREIGN KEY(group_id) REFERENCES navigation_groups(group_id) ON DELETE SET NULL,
                    CHECK((card_type='container' AND container_id IS NOT NULL) OR (card_type='custom' AND container_id IS NULL))
                )"""
            )
            # T02 may pre-create navigation tables from the V11 schema proposal.
            # Add columns introduced by this task without rebuilding or rewriting rows.
            required_columns = {
                "navigation_groups": {
                    "sort_order": "INTEGER NOT NULL DEFAULT 0",
                    "visibility": "INTEGER NOT NULL DEFAULT 1",
                    "created_at": "INTEGER NOT NULL DEFAULT 0",
                    "updated_at": "INTEGER NOT NULL DEFAULT 0",
                },
                "navigation_cards": {
                    "node_id": "TEXT NOT NULL DEFAULT 'local'",
                    "container_id": "TEXT",
                    "card_type": "TEXT NOT NULL DEFAULT 'custom'",
                    "title": "TEXT NOT NULL DEFAULT ''",
                    "group_id": "TEXT",
                    "icon_ref": "TEXT",
                    "internal_url": "TEXT",
                    "external_url": "TEXT",
                    "url_source": "TEXT NOT NULL DEFAULT 'manual'",
                    "manual_lock": "INTEGER NOT NULL DEFAULT 0",
                    "hidden": "INTEGER NOT NULL DEFAULT 0",
                    "sort_order": "INTEGER NOT NULL DEFAULT 0",
                    "desktop_layout_json": "TEXT NOT NULL DEFAULT '{}'",
                    "mobile_layout_json": "TEXT NOT NULL DEFAULT '{}'",
                    "settings_json": "TEXT NOT NULL DEFAULT '{}'",
                    "created_at": "INTEGER NOT NULL DEFAULT 0",
                    "updated_at": "INTEGER NOT NULL DEFAULT 0",
                },
            }
            for table, columns in required_columns.items():
                existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
                for column, definition in columns.items():
                    if column not in existing:
                        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_navigation_cards_group_sort ON navigation_cards(group_id, sort_order, title COLLATE NOCASE)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_navigation_cards_visibility ON navigation_cards(hidden, sort_order)")
            duplicate = conn.execute(
                "SELECT node_id,container_id FROM navigation_cards WHERE card_type='container' AND container_id IS NOT NULL GROUP BY node_id,container_id HAVING COUNT(*)>1 LIMIT 1"
            ).fetchone()
            if duplicate is None:
                conn.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS idx_navigation_container_identity ON navigation_cards(node_id, container_id) WHERE card_type='container' AND container_id IS NOT NULL"
                )
            conn.execute(
                "INSERT INTO navigation_schema_version(singleton,version,updated_at) VALUES(1,1,?) "
                "ON CONFLICT(singleton) DO UPDATE SET version=MAX(navigation_schema_version.version,1), updated_at=excluded.updated_at",
                (_now(),),
            )
            conn.commit()

    @staticmethod
    def _group(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "group_id": row["group_id"],
            "name": row["name"],
            "sort_order": int(row["sort_order"]),
            "visibility": bool(row["visibility"]),
            "created_at": int(row["created_at"]),
            "updated_at": int(row["updated_at"]),
        }

    @staticmethod
    def _card(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "card_id": row["card_id"],
            "node_id": row["node_id"],
            "container_id": row["container_id"],
            "card_type": row["card_type"],
            "title": row["title"],
            "group_id": row["group_id"],
            "icon_ref": row["icon_ref"],
            "internal_url": row["internal_url"],
            "external_url": row["external_url"],
            "url_source": row["url_source"],
            "manual_lock": bool(row["manual_lock"]),
            "hidden": bool(row["hidden"]),
            "sort_order": int(row["sort_order"]),
            "desktop_layout": _decode_object(row["desktop_layout_json"]),
            "mobile_layout": _decode_object(row["mobile_layout_json"]),
            "settings": _decode_object(row["settings_json"]),
            "created_at": int(row["created_at"]),
            "updated_at": int(row["updated_at"]),
        }

    def list_groups(self, include_hidden: bool = True) -> list[dict[str, Any]]:
        with self._lock, self._connection() as conn:
            if include_hidden:
                rows = conn.execute("SELECT * FROM navigation_groups ORDER BY sort_order, name COLLATE NOCASE").fetchall()
            else:
                rows = conn.execute("SELECT * FROM navigation_groups WHERE visibility=1 ORDER BY sort_order, name COLLATE NOCASE").fetchall()
            return [self._group(row) for row in rows]

    def create_group(self, name: Any, sort_order: Any = 0, visibility: Any = True) -> dict[str, Any]:
        safe_name = _bounded_text(name, "group_name", MAX_GROUP_NAME, required=True)
        try:
            order = max(-100000, min(100000, int(sort_order)))
        except (TypeError, ValueError):
            raise NavigationError("invalid_sort_order", "sort_order must be an integer", 422)
        now = _now()
        group_id = str(uuid.uuid4())
        try:
            with self._lock, self._connection() as conn:
                existing = conn.execute("SELECT 1 FROM navigation_groups WHERE name=? COLLATE NOCASE", (safe_name,)).fetchone()
                if existing is not None:
                    raise NavigationError("group_name_conflict", "A group with this name already exists", 409)
                conn.execute(
                    "INSERT INTO navigation_groups(group_id,name,sort_order,visibility,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                    (group_id, safe_name, order, 1 if bool(visibility) else 0, now, now),
                )
                conn.commit()
        except sqlite3.IntegrityError as exc:
            raise NavigationError("group_name_conflict", "A group with this name already exists", 409) from exc
        return self.get_group(group_id)

    def get_group(self, group_id: str) -> dict[str, Any]:
        with self._lock, self._connection() as conn:
            row = conn.execute("SELECT * FROM navigation_groups WHERE group_id=?", (group_id,)).fetchone()
        if row is None:
            raise NavigationError("group_not_found", "Navigation group was not found", 404)
        return self._group(row)

    def update_group(self, group_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        allowed = {"name", "sort_order", "visibility"}
        unknown = set(changes) - allowed
        if unknown:
            raise NavigationError("unsupported_group_fields", "Unsupported group fields", 422, {"fields": sorted(unknown)})
        if not changes:
            return self.get_group(group_id)
        assignments: list[str] = []
        values: list[Any] = []
        new_name = None
        if "name" in changes:
            new_name = _bounded_text(changes["name"], "group_name", MAX_GROUP_NAME, required=True)
            assignments.append("name=?")
            values.append(new_name)
        if "sort_order" in changes:
            try:
                values.append(max(-100000, min(100000, int(changes["sort_order"]))))
            except (TypeError, ValueError):
                raise NavigationError("invalid_sort_order", "sort_order must be an integer", 422)
            assignments.append("sort_order=?")
        if "visibility" in changes:
            assignments.append("visibility=?")
            values.append(1 if bool(changes["visibility"]) else 0)
        assignments.append("updated_at=?")
        values.append(_now())
        values.append(group_id)
        try:
            with self._lock, self._connection() as conn:
                current = conn.execute("SELECT updated_at FROM navigation_groups WHERE group_id=?", (group_id,)).fetchone()
                if current is None:
                    raise NavigationError("group_not_found", "Navigation group was not found", 404)
                if "name" in changes:
                    duplicate = conn.execute(
                        "SELECT 1 FROM navigation_groups WHERE name=? COLLATE NOCASE AND group_id<>?",
                        (new_name, group_id),
                    ).fetchone()
                    if duplicate is not None:
                        raise NavigationError("group_name_conflict", "A group with this name already exists", 409)
                values[-2] = max(int(values[-2]), int(current["updated_at"]) + 1)
                cursor = conn.execute(f"UPDATE navigation_groups SET {','.join(assignments)} WHERE group_id=?", values)
                if cursor.rowcount == 0:
                    raise NavigationError("group_not_found", "Navigation group was not found", 404)
                conn.commit()
        except sqlite3.IntegrityError as exc:
            raise NavigationError("group_name_conflict", "A group with this name already exists", 409) from exc
        return self.get_group(group_id)

    def delete_group(self, group_id: str) -> dict[str, Any]:
        with self._lock, self._connection() as conn:
            row = conn.execute("SELECT group_id FROM navigation_groups WHERE group_id=?", (group_id,)).fetchone()
            if row is None:
                raise NavigationError("group_not_found", "Navigation group was not found", 404)
            affected = conn.execute("SELECT COUNT(*) FROM navigation_cards WHERE group_id=?", (group_id,)).fetchone()[0]
            conn.execute("UPDATE navigation_cards SET group_id=NULL, updated_at=? WHERE group_id=?", (_now(), group_id))
            conn.execute("DELETE FROM navigation_groups WHERE group_id=?", (group_id,))
            conn.commit()
        return {"deleted": True, "group_id": group_id, "cards_unassigned": int(affected)}

    def list_cards(self, include_hidden: bool = False, group_id: str | None = None) -> list[dict[str, Any]]:
        query = "SELECT * FROM navigation_cards"
        clauses: list[str] = []
        params: list[Any] = []
        if not include_hidden:
            clauses.append("hidden=0")
        if group_id is not None:
            clauses.append("group_id=?")
            params.append(group_id)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY COALESCE((SELECT sort_order FROM navigation_groups g WHERE g.group_id=navigation_cards.group_id), 2147483647), sort_order, title COLLATE NOCASE"
        with self._lock, self._connection() as conn:
            rows = conn.execute(query, params).fetchall()
            return [self._card(row) for row in rows]

    def get_card(self, card_id: str) -> dict[str, Any]:
        with self._lock, self._connection() as conn:
            row = conn.execute("SELECT * FROM navigation_cards WHERE card_id=?", (card_id,)).fetchone()
        if row is None:
            raise NavigationError("card_not_found", "Navigation card was not found", 404)
        return self._card(row)

    def _validate_group(self, conn: sqlite3.Connection, group_id: str | None) -> None:
        if group_id is None:
            return
        row = conn.execute("SELECT 1 FROM navigation_groups WHERE group_id=?", (group_id,)).fetchone()
        if row is None:
            raise NavigationError("group_not_found", "Navigation group was not found", 404)

    def create_card(self, payload: dict[str, Any]) -> dict[str, Any]:
        allowed = {
            "node_id", "container_id", "card_type", "title", "group_id", "icon_ref",
            "internal_url", "external_url", "url_source", "manual_lock", "hidden", "sort_order",
            "desktop_layout", "mobile_layout", "settings",
        }
        unknown = set(payload) - allowed
        if unknown:
            raise NavigationError("unsupported_card_fields", "Unsupported card fields", 422, {"fields": sorted(unknown)})
        card_type = payload.get("card_type", "custom")
        if card_type not in {"container", "custom"}:
            raise NavigationError("invalid_card_type", "card_type must be container or custom", 422)
        container_id = payload.get("container_id")
        if card_type == "container":
            if not isinstance(container_id, str) or not re.fullmatch(r"[a-fA-F0-9]{12,64}", container_id):
                raise NavigationError("invalid_container_id", "container_id must be a 12-64 character Docker ID", 422)
            container_id = container_id.lower()
        elif container_id is not None:
            raise NavigationError("invalid_container_id", "Custom cards cannot reference a Docker container", 422)
        title = _bounded_text(payload.get("title"), "title", MAX_TITLE, required=True)
        node_id = _bounded_text(payload.get("node_id", "local"), "node_id", 64, required=True)
        if node_id != "local" and not _known_remote_node(node_id):
            raise NavigationError("unsupported_navigation_node", "The node is not a registered remote node", 422)
        group_id = _bounded_text(payload.get("group_id"), "group_id", 64)
        icon_ref = _safe_icon_ref(payload.get("icon_ref"))
        internal_url = validate_http_url(payload.get("internal_url"), "internal_url")
        external_url = validate_http_url(payload.get("external_url"), "external_url")
        url_source = payload.get("url_source", "manual")
        if url_source not in {"manual", "auto", "lucky"}:
            raise NavigationError("invalid_url_source", "url_source must be manual, auto, or lucky", 422)
        try:
            sort_order = max(-100000, min(100000, int(payload.get("sort_order", 0))))
        except (TypeError, ValueError):
            raise NavigationError("invalid_sort_order", "sort_order must be an integer", 422)
        desktop_json = _json_object(payload.get("desktop_layout"), "desktop_layout", 8192)
        mobile_json = _json_object(payload.get("mobile_layout"), "mobile_layout", 8192)
        settings_json = _json_object(payload.get("settings"), "settings", MAX_JSON_BYTES)
        now = _now()
        card_id = str(uuid.uuid4())
        try:
            with self._lock, self._connection() as conn:
                self._validate_group(conn, group_id)
                if card_type == "container":
                    existing = conn.execute("SELECT 1 FROM navigation_cards WHERE node_id=? AND container_id=? AND card_type='container'", (node_id, container_id)).fetchone()
                    if existing is not None:
                        raise NavigationError("container_card_exists", "A navigation card already exists for this container and node", 409)
                conn.execute(
                    """INSERT INTO navigation_cards(
                        card_id,node_id,container_id,card_type,title,group_id,icon_ref,internal_url,external_url,
                        url_source,manual_lock,hidden,sort_order,desktop_layout_json,mobile_layout_json,settings_json,created_at,updated_at
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        card_id, node_id, container_id, card_type, title, group_id, icon_ref, internal_url, external_url,
                        url_source, 1 if bool(payload.get("manual_lock", False)) else 0,
                        1 if bool(payload.get("hidden", False)) else 0, sort_order,
                        desktop_json, mobile_json, settings_json, now, now,
                    ),
                )
                conn.commit()
        except sqlite3.IntegrityError as exc:
            raise NavigationError("container_card_exists", "A navigation card already exists for this container and node", 409) from exc
        return self.get_card(card_id)

    def rebind_container(self, card_id: str, container_id: str) -> dict[str, Any]:
        """Point a container card at the re-created container with the same name."""
        if not re.fullmatch(r"[a-fA-F0-9]{12,64}", container_id or ""):
            raise NavigationError("invalid_container_id", "container_id must be a 12-64 character Docker ID", 422)
        with self._lock, self._connection() as conn:
            row = conn.execute("SELECT node_id FROM navigation_cards WHERE card_id=? AND card_type='container'", (card_id,)).fetchone()
            if row is None:
                raise NavigationError("card_not_found", "Navigation card was not found", 404)
            clash = conn.execute("SELECT 1 FROM navigation_cards WHERE node_id=? AND container_id=? AND card_type='container' AND card_id<>?",
                                 (row["node_id"], container_id.lower(), card_id)).fetchone()
            if clash:
                raise NavigationError("container_card_exists", "Another card already uses this container", 409)
            conn.execute("UPDATE navigation_cards SET container_id=?, updated_at=MAX(updated_at+1, ?) WHERE card_id=?", (container_id.lower(), _now(), card_id))
        return self.get_card(card_id)

    def update_card(self, card_id: str, changes: dict[str, Any], expected_updated_at: int | None = None) -> dict[str, Any]:
        allowed = {
            "title", "group_id", "icon_ref", "internal_url", "external_url", "url_source",
            "manual_lock", "hidden", "sort_order", "desktop_layout", "mobile_layout", "settings",
        }
        unknown = set(changes) - allowed
        if unknown:
            raise NavigationError("unsupported_card_fields", "Unsupported card fields", 422, {"fields": sorted(unknown)})
        if not changes:
            return self.get_card(card_id)
        mapping = {
            "title": ("title", lambda v: _bounded_text(v, "title", MAX_TITLE, required=True)),
            "group_id": ("group_id", lambda v: _bounded_text(v, "group_id", 64)),
            "icon_ref": ("icon_ref", _safe_icon_ref),
            "internal_url": ("internal_url", lambda v: validate_http_url(v, "internal_url")),
            "external_url": ("external_url", lambda v: validate_http_url(v, "external_url")),
            "url_source": ("url_source", _safe_url_source),
            "manual_lock": ("manual_lock", lambda v: 1 if bool(v) else 0),
            "hidden": ("hidden", lambda v: 1 if bool(v) else 0),
            "sort_order": ("sort_order", lambda v: max(-100000, min(100000, int(v)))),
            "desktop_layout": ("desktop_layout_json", lambda v: _json_object(v, "desktop_layout", 8192)),
            "mobile_layout": ("mobile_layout_json", lambda v: _json_object(v, "mobile_layout", 8192)),
            "settings": ("settings_json", lambda v: _json_object(v, "settings", MAX_JSON_BYTES)),
        }
        assignments: list[str] = []
        values: list[Any] = []
        for key, value in changes.items():
            column, converter = mapping[key]
            try:
                converted = converter(value)
            except (TypeError, ValueError) as exc:
                raise NavigationError("invalid_" + key, f"Invalid value for {key}", 422) from exc
            assignments.append(column + "=?")
            values.append(converted)
        assignments.append("updated_at=?")
        values.append(_now())
        values.append(card_id)
        with self._lock, self._connection() as conn:
            self._validate_group(conn, changes.get("group_id")) if "group_id" in changes else None
            row = conn.execute("SELECT updated_at FROM navigation_cards WHERE card_id=?", (card_id,)).fetchone()
            if row is None:
                raise NavigationError("card_not_found", "Navigation card was not found", 404)
            if expected_updated_at is not None and int(row["updated_at"]) != int(expected_updated_at):
                raise NavigationError("card_conflict", "Navigation card changed since it was loaded; refresh before saving", 409, {"current_updated_at": int(row["updated_at"])})
            values[-2] = max(int(values[-2]), int(row["updated_at"]) + 1)
            try:
                conn.execute(f"UPDATE navigation_cards SET {','.join(assignments)} WHERE card_id=?", values)
                conn.commit()
            except sqlite3.IntegrityError as exc:
                raise NavigationError("card_conflict", "Navigation card conflicts with an existing record", 409) from exc
        return self.get_card(card_id)

    def delete_card(self, card_id: str) -> dict[str, Any]:
        with self._lock, self._connection() as conn:
            cursor = conn.execute("DELETE FROM navigation_cards WHERE card_id=?", (card_id,))
            conn.commit()
            if cursor.rowcount == 0:
                raise NavigationError("card_not_found", "Navigation card was not found", 404)
        return {"deleted": True, "card_id": card_id}
