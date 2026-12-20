from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from app.services.navigation_discovery import LABEL_PREFIXES, _truthy
from app.storage.navigation_db import NavigationError, NavigationStore, validate_http_url, validate_icon_ref
from app.storage.navigation_discovery_db import DiscoveryStateError, NavigationDiscoveryStore, candidate_identity
from app.services.navigation_identity import identity_from_item, fingerprint_from_item, inventory_is_complete
from app.storage.navigation_identity_db import NavigationIdentityStore, NavigationIdentityError

_CONTAINER_ID = re.compile(r"^[a-fA-F0-9]{12,64}$")


def _clean(value: Any, maximum: int, fallback: str = "") -> str:
    if not isinstance(value, str):
        return fallback
    text = "".join(ch for ch in value.strip() if ord(ch) >= 32 and ord(ch) != 127)
    return text[:maximum] or fallback


def _label_value(labels: dict[str, Any], suffix: str) -> str | None:
    for prefix in LABEL_PREFIXES:
        value = labels.get(prefix + suffix)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _normalized_candidate(item: dict[str, Any]) -> dict[str, Any] | None:
    container_id = str(item.get("id", "")).lower()
    if not _CONTAINER_ID.fullmatch(container_id):
        return None
    names = item.get("names") if isinstance(item.get("names"), list) else []
    name = _clean(next((value for value in names if isinstance(value, str) and value.strip()), container_id[:12]), 160, container_id[:12]).lstrip("/")
    labels = item.get("labels") if isinstance(item.get("labels"), dict) else {}
    web_capable = _truthy(_label_value(labels, "web"))
    hidden = _truthy(_label_value(labels, "hide"))
    title = _clean(_label_value(labels, "title"), 120, name)
    group_name = _clean(_label_value(labels, "group"), 64) or None
    icon_ref = None
    raw_icon = _label_value(labels, "icon")
    if raw_icon:
        try:
            icon_ref = validate_icon_ref(raw_icon)
        except NavigationError:
            icon_ref = None
    internal_url = external_url = None
    raw_internal = _label_value(labels, "url")
    raw_external = _label_value(labels, "external_url")
    # URLs are only considered when the service explicitly declares itself web-capable.
    if web_capable and raw_internal:
        try:
            internal_url = validate_http_url(raw_internal, "suggested_internal_url")
        except NavigationError:
            internal_url = None
    if web_capable and raw_external:
        try:
            external_url = validate_http_url(raw_external, "suggested_external_url")
        except NavigationError:
            external_url = None
    state = _clean(item.get("state"), 40, "unknown")
    status = _clean(item.get("status"), 160)
    image = _clean(item.get("image"), 256)
    ports = item.get("ports") if isinstance(item.get("ports"), list) else []
    safe_ports = []
    for port in ports[:20]:
        if isinstance(port, dict):
            safe_ports.append({
                "private_port": port.get("PrivatePort", port.get("private_port")),
                "public_port": port.get("PublicPort", port.get("public_port")),
                "type": _clean(port.get("Type", port.get("type", "tcp")), 8, "tcp"),
            })
    metadata = {"ports": safe_ports, "web_capable_explicit": web_capable, "identity_fingerprint": fingerprint_from_item(item)}
    stable_identity = identity_from_item(item)
    if stable_identity:
        # The app owns this identity. Custom labels are optional; standalone containers
        # fall back to their existing Docker name plus a metadata fingerprint.
        metadata["stable_identity_key"] = stable_identity["identity_key"]
        metadata["stable_identity_source"] = stable_identity["identity_source"]
        if stable_identity.get("project_name"):
            metadata["compose_project"] = stable_identity["project_name"]
        if stable_identity.get("service_name"):
            metadata["compose_service"] = stable_identity["service_name"]
    fingerprint_source = {
        "name": name, "image": image, "state": state, "status": status,
        "title": title, "group_name": group_name, "icon_ref": icon_ref,
        "internal_url": internal_url, "external_url": external_url,
        "web_capable": web_capable, "hidden": hidden, "metadata": metadata,
    }
    fingerprint = hashlib.sha256(json.dumps(fingerprint_source, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    return {
        "candidate_id": candidate_identity("local", container_id),
        "node_id": "local", "container_id": container_id, "name": name, "image": image,
        "state": state, "status": status, "title": title, "group_name": group_name,
        "icon_ref": icon_ref, "suggested_internal_url": internal_url,
        "suggested_external_url": external_url, "web_capable": web_capable,
        "hidden_by_label": hidden, "fingerprint": fingerprint, "metadata": metadata,
    }


class NavigationReconciliation:
    """Persists safe discovery candidates; card creation always requires explicit approval."""

    def __init__(self, discovery_store: NavigationDiscoveryStore, navigation_store: NavigationStore, identity_store: NavigationIdentityStore | None = None):
        self.discovery_store = discovery_store
        self.navigation_store = navigation_store
        self.identity_store = identity_store

    def snapshot(self, engine: Any, limit: int = 200) -> dict[str, Any]:
        if engine is None:
            return {"available": False, "state": "engine_unavailable", "items": [], "count": 0}
        bounded = max(1, min(int(limit), 200))
        try:
            response = engine.list_containers(bounded)
        except Exception as exc:
            code = getattr(exc, "code", "docker_engine_unavailable")
            return {"available": False, "state": "engine_error", "error": str(code)[:80], "items": [], "count": 0}
        if not isinstance(response, dict) or not isinstance(response.get("items"), list):
            return {"available": False, "state": "invalid_engine_response", "items": [], "count": 0}
        items = [candidate for raw in response["items"] if isinstance(raw, dict) for candidate in [_normalized_candidate(raw)] if candidate]
        return {
            "available": True,
            "state": "ready",
            "items": items,
            "count": len(items),
            "truncated": bool(response.get("truncated", False)),
            "limit": max(1, min(int(response.get("limit", bounded)), 200)),
            "inventory_complete": inventory_is_complete(response, bounded) and len(items) == len(response["items"]),
        }

    def reconcile(self, engine: Any, *, apply: bool = False, limit: int = 200) -> dict[str, Any]:
        snapshot = self.snapshot(engine, limit)
        if not snapshot["available"]:
            return {**snapshot, "apply": bool(apply), "inserted": 0, "updated": 0, "marked_missing": 0}
        if not apply:
            existing = {
                item["container_id"]: item
                for item in self.discovery_store.list_candidates(limit=200)
            }
            additions = sum(1 for item in snapshot["items"] if item["container_id"] not in existing)
            changed = sum(1 for item in snapshot["items"] if item["container_id"] in existing and item["fingerprint"] != existing[item["container_id"]]["fingerprint"])
            return {
                **snapshot, "apply": False, "inserted": additions, "updated": changed,
                "marked_missing": 0, "preview_only": True,
                "message": "Preview only. Use apply=true to persist discovery candidates; no navigation cards are created.",
            }
        result = self.discovery_store.upsert_snapshot(snapshot["items"], inventory_complete=snapshot["inventory_complete"])
        identity_result = {"status": "not_configured", "bound": 0, "rebound": 0}
        if self.identity_store is not None:
            try:
                from app.services.navigation_identity import NavigationIdentityService
                previous_candidates = self.discovery_store.list_candidates(
                    lifecycle_state="accepted", presence_state="missing", limit=200
                )
                identity_result = NavigationIdentityService(self.identity_store).reconcile_items(
                    snapshot["items"], inventory_complete=snapshot["inventory_complete"],
                    previous_candidates=previous_candidates,
                )
            except Exception:
                # Discovery must remain available even if a navigation identity mapping conflicts.
                identity_result = {"status": "pending", "reason": "identity_reconciliation_failed", "bound": 0, "rebound": 0}
        return {
            **snapshot, **result, "identity_reconciliation": identity_result, "apply": True, "preview_only": False,
            "message": "Discovery state saved. Existing cards are rebound using app-owned identity, built-in Compose metadata, or a conservative match against the previously observed container fingerprint. Ambiguous matches require administrator confirmation.",
        }

    def list_candidates(self, *, lifecycle_state: str | None = None, presence_state: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        return self.discovery_store.list_candidates(lifecycle_state=lifecycle_state, presence_state=presence_state, limit=limit)

    def accept(self, candidate_id: str, changes: dict[str, Any] | None = None, *, auto: bool = False) -> dict[str, Any]:
        candidate = self.discovery_store.get_candidate(candidate_id)
        if candidate["lifecycle_state"] == "accepted" and candidate.get("card_id"):
            try:
                return {"candidate": candidate, "card": self.navigation_store.get_card(candidate["card_id"]), "already_accepted": True}
            except NavigationError:
                pass
        if candidate["presence_state"] != "active":
            raise DiscoveryStateError("candidate_not_active", "A missing container cannot be accepted; reconcile the Docker inventory first", 409)
        existing = next((card for card in self.navigation_store.list_cards(include_hidden=True) if card.get("card_type") == "container" and card.get("node_id") == candidate["node_id"] and card.get("container_id") == candidate["container_id"]), None)
        if existing:
            identity_binding = self._bind_candidate_identity(candidate, existing["card_id"])
            saved = self.discovery_store.set_lifecycle(candidate_id, "accepted", card_id=existing["card_id"])
            return {"candidate": saved, "card": existing, "already_configured": True, "identity_binding": identity_binding}

        supplied = dict(changes or {})
        group_id = supplied.get("group_id")
        if group_id is None and candidate.get("group_name"):
            group = next((item for item in self.navigation_store.list_groups(include_hidden=True) if item["name"].casefold() == candidate["group_name"].casefold()), None)
            group_id = group["group_id"] if group else None
        manual_fields = {key for key in ("title", "group_id", "icon_ref", "internal_url", "external_url", "hidden", "sort_order", "manual_lock") if key in supplied}
        manual_lock = bool(supplied.get("manual_lock", False))
        internal_url = supplied.get("internal_url", candidate.get("suggested_internal_url"))
        external_url = supplied.get("external_url", candidate.get("suggested_external_url"))
        url_source = "manual" if manual_lock or "internal_url" in supplied or "external_url" in supplied else ("auto" if internal_url or external_url else "manual")
        payload = {
            "card_type": "container", "node_id": candidate["node_id"], "container_id": candidate["container_id"],
            "title": supplied.get("title") or candidate["title"],
            "group_id": group_id,
            "icon_ref": supplied.get("icon_ref", candidate.get("icon_ref")),
            "internal_url": internal_url,
            "external_url": external_url,
            "url_source": url_source,
            "manual_lock": manual_lock,
            "hidden": bool(supplied.get("hidden", candidate["hidden_by_label"])),
            "sort_order": supplied.get("sort_order", 0),
            "settings": {"discovery": {"source": "auto" if auto else "docker_labels", "fingerprint": candidate["fingerprint"]}},
        }
        try:
            card = self.navigation_store.create_card(payload)
        except NavigationError as exc:
            if exc.code == "container_card_exists":
                existing = next((item for item in self.navigation_store.list_cards(include_hidden=True) if item.get("card_type") == "container" and item.get("container_id") == candidate["container_id"]), None)
                if existing:
                    saved = self.discovery_store.set_lifecycle(candidate_id, "accepted", card_id=existing["card_id"])
                    return {"candidate": saved, "card": existing, "already_configured": True}
            raise
        identity_binding = self._bind_candidate_identity(candidate, card["card_id"])
        saved = self.discovery_store.set_lifecycle(candidate_id, "accepted", card_id=card["card_id"])
        return {"candidate": saved, "card": card, "already_accepted": False, "manual_fields": sorted(manual_fields), "identity_binding": identity_binding}

    def _bind_candidate_identity(self, candidate: dict[str, Any], card_id: str) -> dict[str, Any]:
        if self.identity_store is None:
            return {"status": "not_configured"}
        metadata = candidate.get("metadata") if isinstance(candidate.get("metadata"), dict) else {}
        identity_key = metadata.get("stable_identity_key")
        identity_source = metadata.get("stable_identity_source")
        if not identity_key or identity_source not in {"app_label", "compose", "container_metadata"}:
            return {"status": "not_available", "reason": "container_metadata_unavailable"}
        try:
            self.identity_store.bind_card(
                card_id, identity_key, identity_source,
                expected_container_id=candidate["container_id"],
                project_name=metadata.get("compose_project"),
                service_name=metadata.get("compose_service"),
                container_name=candidate.get("name"),
                fingerprint=metadata.get("identity_fingerprint"),
            )
            return {"status": "bound", "identity_key": identity_key, "identity_source": identity_source}
        except NavigationIdentityError as exc:
            return {"status": "conflict", "code": exc.code, "message": exc.message}

    def ignore(self, candidate_id: str) -> dict[str, Any]:
        candidate = self.discovery_store.get_candidate(candidate_id)
        if candidate["lifecycle_state"] == "accepted":
            raise DiscoveryStateError("candidate_already_accepted", "An accepted candidate cannot be ignored", 409)
        return self.discovery_store.set_lifecycle(candidate_id, "ignored")

    def reopen(self, candidate_id: str) -> dict[str, Any]:
        candidate = self.discovery_store.get_candidate(candidate_id)
        if candidate["lifecycle_state"] == "accepted":
            raise DiscoveryStateError("candidate_already_accepted", "An accepted candidate cannot be reopened", 409)
        return self.discovery_store.set_lifecycle(candidate_id, "pending")
