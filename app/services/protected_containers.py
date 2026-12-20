"""Protected containers: only administrators can see them.

An administrator marks containers by name (names survive a rebuild, IDs do not).
For everyone else — operators, viewers and display screens — those containers
are left out of the container list, their navigation cards are hidden, and
direct requests for them answer "not found".
"""
from __future__ import annotations

import json
import re
import threading
import time
from typing import Any

SETTING_KEY = "protected_containers"
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,159}$")
MAX_NAMES = 200
_CACHE_SECONDS = 10.0

_lock = threading.Lock()
_ids_cache: tuple[float, frozenset[str], frozenset[str]] | None = None


def is_admin(user: dict[str, Any] | None) -> bool:
    return bool(user) and user.get("role") == "admin" and not user.get("display_link_id")


def names(app_db: Any) -> list[str]:
    try:
        raw = json.loads(app_db.get_setting(SETTING_KEY, "") or "[]")
    except (ValueError, AttributeError):
        return []
    return sorted({str(item) for item in raw if isinstance(item, str) and NAME_RE.fullmatch(item)}, key=str.casefold) if isinstance(raw, list) else []


def save(app_db: Any, values: list[str]) -> list[str]:
    global _ids_cache
    clean = sorted({str(item).strip().lstrip("/") for item in values if NAME_RE.fullmatch(str(item).strip().lstrip("/"))}, key=str.casefold)
    if len(clean) > MAX_NAMES:
        raise ValueError("too_many_protected_containers")
    app_db.set_setting(SETTING_KEY, json.dumps(clean))
    with _lock:
        _ids_cache = None
    return clean


def _name_set(app_db: Any) -> frozenset[str]:
    return frozenset(item.casefold() for item in names(app_db))


def item_protected(item: dict[str, Any], protected: frozenset[str]) -> bool:
    candidates = list(item.get("names") or [])
    if item.get("name"):
        candidates.append(item["name"])
    return any(str(name).lstrip("/").casefold() in protected for name in candidates)


def protected_ids(app_db: Any, engine: Any) -> frozenset[str]:
    """IDs of the protected containers that exist now (cached briefly)."""
    global _ids_cache
    protected = _name_set(app_db)
    if not protected or engine is None or not getattr(engine, "enabled", False):
        return frozenset()
    now = time.monotonic()
    with _lock:
        if _ids_cache is not None and now - _ids_cache[0] < _CACHE_SECONDS and _ids_cache[2] == protected:
            return _ids_cache[1]
    try:
        items = engine.list_containers(200).get("items", [])
    except Exception:
        items = []
    ids = frozenset(str(item.get("id", "")).lower() for item in items if item_protected(item, protected))
    with _lock:
        _ids_cache = (now, ids, protected)
    return ids


def id_protected(container_id: str, ids: frozenset[str]) -> bool:
    """Docker accepts any unique ID prefix, so a prefix of a protected ID counts."""
    value = str(container_id or "").lower()
    return bool(value) and any(item.startswith(value) for item in ids)


def filter_listing(result: dict[str, Any], app_db: Any, user: dict[str, Any]) -> dict[str, Any]:
    protected = _name_set(app_db)
    if not protected or not isinstance(result, dict):
        return result
    items = result.get("items") or []
    if is_admin(user):
        return {**result, "items": [{**item, "protected": item_protected(item, protected)} for item in items]}
    kept = [item for item in items if not item_protected(item, protected)]
    return {**result, "items": kept, "count": len(kept)} if "count" in result else {**result, "items": kept}


def hidden_for(user: dict[str, Any], container_id: str, app_db: Any, engine: Any) -> bool:
    if is_admin(user):
        return False
    protected = _name_set(app_db)
    if not protected:
        return False
    if str(container_id or "").lstrip("/").casefold() in protected:
        return True
    return id_protected(container_id, protected_ids(app_db, engine))


def filter_cards(cards: list[dict[str, Any]], app_db: Any, engine: Any) -> list[dict[str, Any]]:
    """Drop cards of protected containers: by local container id, or by the
    container name recorded on cards linked automatically (remote nodes too)."""
    protected = _name_set(app_db)
    if not protected:
        return cards
    ids = protected_ids(app_db, engine)
    kept = []
    for card in cards:
        linked = (card.get("settings") or {}).get("container") if isinstance(card.get("settings"), dict) else None
        name = str((linked or {}).get("name") or "").casefold()
        if name and name in protected:
            continue
        if card.get("container_id") and (card.get("node_id") or "local") == "local" and id_protected(card["container_id"], ids):
            continue
        kept.append(card)
    return kept


def invalidate() -> None:
    global _ids_cache
    with _lock:
        _ids_cache = None
