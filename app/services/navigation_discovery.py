from __future__ import annotations

from typing import Any

from app.storage.navigation_db import NavigationStore, NavigationError, validate_http_url, validate_icon_ref


LABEL_PREFIXES = ("qnap.monitoring.", "com.qnap-monitoring.")


def _label(labels: dict[str, Any], suffix: str) -> str | None:
    for prefix in LABEL_PREFIXES:
        value = labels.get(prefix + suffix)
        if isinstance(value, str) and value.strip():
            return value.strip()[:2048]
    return None


def _truthy(value: str | None) -> bool:
    return isinstance(value, str) and value.strip().lower() in {"1", "true", "yes", "on"}


class NavigationDiscovery:
    """Builds safe navigation candidates from Docker metadata without activating links."""

    def __init__(self, store: NavigationStore):
        self.store = store

    def candidates(self, engine: Any, limit: int = 200) -> dict[str, Any]:
        if engine is None:
            return {"available": False, "state": "engine_unavailable", "items": [], "count": 0}
        try:
            response = engine.list_containers(max(1, min(int(limit), 200)))
        except Exception as exc:
            code = getattr(exc, "code", "docker_engine_unavailable")
            return {"available": False, "state": "engine_error", "error": str(code)[:80], "items": [], "count": 0}

        items = response.get("items", []) if isinstance(response, dict) else []
        configured = {
            card.get("container_id"): card
            for card in self.store.list_cards(include_hidden=True)
            if card.get("card_type") == "container" and card.get("node_id") == "local"
        }
        result: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            container_id = str(item.get("id", ""))[:128]
            if not container_id:
                continue
            names = item.get("names") if isinstance(item.get("names"), list) else []
            name = next((str(value)[:160] for value in names if isinstance(value, str) and value), container_id[:12])
            labels = item.get("labels") if isinstance(item.get("labels"), dict) else {}
            raw_title = _label(labels, "title") or name
            title = "".join(ch for ch in raw_title if ord(ch) >= 32).strip()[:120] or name
            raw_group = _label(labels, "group")
            group = "".join(ch for ch in raw_group if ord(ch) >= 32).strip()[:64] if raw_group else None
            raw_icon = _label(labels, "icon")
            try:
                icon = validate_icon_ref(raw_icon) if raw_icon else None
            except NavigationError:
                icon = None
            web_capable = _truthy(_label(labels, "web"))
            hide = _truthy(_label(labels, "hide"))
            raw_url = _label(labels, "url")
            try:
                suggested_url = validate_http_url(raw_url, "suggested_url") if raw_url else None
            except Exception:
                suggested_url = None
            card = configured.get(container_id)
            result.append({
                "container_id": container_id,
                "name": name,
                "title": title[:120],
                "image": str(item.get("image", ""))[:256],
                "state": str(item.get("state", "unknown"))[:40],
                "status": str(item.get("status", ""))[:160],
                "ports": item.get("ports", [])[:40] if isinstance(item.get("ports"), list) else [],
                "web_capable_explicit": web_capable,
                "suggested_url": suggested_url,
                "suggested_group": group,
                "suggested_icon": icon,
                "hidden_by_label": hide,
                "configured": card is not None,
                "configured_card_id": card.get("card_id") if card else None,
                "review_required": not hide and not (web_capable and suggested_url),
                "activation": "manual_review_required",
            })
        return {
            "available": True,
            "state": "ready",
            "count": len(result),
            "truncated": bool(response.get("truncated", False)),
            "limit": int(response.get("limit", limit)),
            "items": result,
            "policy": {
                "published_ports_are_not_assumed_http": True,
                "only_explicit_labels_can_suggest_urls": True,
                "candidates_are_not_automatically_activated": True,
            },
        }
