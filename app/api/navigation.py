from __future__ import annotations

from pathlib import Path
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.auth.dependencies import current_user, require_role
from app.config import settings
from app.services.navigation_discovery import NavigationDiscovery
from app.storage.navigation_db import NavigationError, NavigationStore, validate_http_url, validate_icon_ref

router = APIRouter(prefix="/api/navigation", tags=["navigation"])


class GroupCreateBody(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    sort_order: int = Field(default=0, ge=-100000, le=100000)
    visibility: bool = True


class GroupUpdateBody(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    sort_order: int | None = Field(default=None, ge=-100000, le=100000)
    visibility: bool | None = None


class CardCreateBody(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    card_type: str = Field(default="custom")
    node_id: str = Field(default="local", min_length=1, max_length=64)
    container_id: str | None = Field(default=None, max_length=64)
    group_id: str | None = Field(default=None, max_length=64)
    icon_ref: str | None = Field(default=None, max_length=512)
    internal_url: str | None = Field(default=None, max_length=2048)
    external_url: str | None = Field(default=None, max_length=2048)
    url_source: str = Field(default="manual")
    manual_lock: bool = False
    hidden: bool = False
    sort_order: int = Field(default=0, ge=-100000, le=100000)
    desktop_layout: dict[str, Any] = Field(default_factory=dict)
    mobile_layout: dict[str, Any] = Field(default_factory=dict)
    settings: dict[str, Any] = Field(default_factory=dict)


class CardFromContainerBody(BaseModel):
    container_id: str = Field(min_length=12, max_length=64)
    title: str | None = Field(default=None, max_length=120)
    group_id: str | None = Field(default=None, max_length=64)
    icon_ref: str | None = Field(default=None, max_length=512)
    internal_url: str | None = Field(default=None, max_length=2048)
    external_url: str | None = Field(default=None, max_length=2048)
    manual_lock: bool = False
    hidden: bool = False
    sort_order: int = Field(default=0, ge=-100000, le=100000)


class CardUpdateBody(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    group_id: str | None = Field(default=None, max_length=64)
    icon_ref: str | None = Field(default=None, max_length=512)
    internal_url: str | None = Field(default=None, max_length=2048)
    external_url: str | None = Field(default=None, max_length=2048)
    url_source: str | None = None
    manual_lock: bool | None = None
    hidden: bool | None = None
    sort_order: int | None = Field(default=None, ge=-100000, le=100000)
    desktop_layout: dict[str, Any] | None = None
    mobile_layout: dict[str, Any] | None = None
    settings: dict[str, Any] | None = None
    expected_updated_at: int | None = Field(default=None, ge=0)


MAX_ALLOWED_USERS = 200


def card_visible_to(card: dict[str, Any], user: dict[str, Any]) -> bool:
    """Admins see every card. A card whose settings list allowed_user_ids is
    shown only to those users; display screens count as non-admin viewers."""
    if user.get("role") == "admin" and not user.get("display_link_id"):
        return True
    allowed = (card.get("settings") or {}).get("allowed_user_ids") or []
    return not allowed or user.get("id") in allowed


def _visible_cards(request: Request, user: dict[str, Any], cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per-user card access, and protected containers' cards only for administrators."""
    from app.services import protected_containers
    cards = [card for card in cards if card_visible_to(card, user)]
    if protected_containers.is_admin(user):
        return cards
    hidden = protected_containers.protected_ids(request.app.state.app_db, getattr(request.app.state, "docker_engine", None))
    if not hidden:
        return cards
    return [card for card in cards if not (card.get("container_id") and protected_containers.id_protected(card["container_id"], hidden))]


def _normalize_access(values: dict[str, Any]) -> dict[str, Any]:
    settings_value = values.get("settings")
    if isinstance(settings_value, dict) and "integration_instance_id" in settings_value:
        instance_id = settings_value.get("integration_instance_id")
        if instance_id in (None, ""):
            settings_value = {key: value for key, value in settings_value.items() if key != "integration_instance_id"}
        elif not isinstance(instance_id, str) or len(instance_id) > 64 or not re.fullmatch(r"[A-Za-z0-9._:-]+", instance_id):
            raise HTTPException(status_code=422, detail={"code": "invalid_integration_binding", "message": "integration_instance_id is invalid"})
        values = {**values, "settings": settings_value}
    if not isinstance(settings_value, dict) or "allowed_user_ids" not in settings_value:
        return values
    raw = settings_value.get("allowed_user_ids") or []
    if not isinstance(raw, list) or len(raw) > MAX_ALLOWED_USERS or not all(isinstance(item, int) and not isinstance(item, bool) and item > 0 for item in raw):
        raise HTTPException(status_code=422, detail={"code": "invalid_allowed_users", "message": "allowed_user_ids must be a list of user ids"})
    cleaned = dict(settings_value)
    if raw:
        cleaned["allowed_user_ids"] = sorted(set(raw))
    else:
        cleaned.pop("allowed_user_ids", None)
    return {**values, "settings": cleaned}


def _store(request: Request) -> NavigationStore:
    service = getattr(request.app.state, "navigation_store", None)
    if service is None:
        config = getattr(request.app.state, "config", None)
        db_path = getattr(config, "app_db", settings.app_db)
        service = NavigationStore(Path(db_path))
        request.app.state.navigation_store = service
    return service


def _discovery(request: Request) -> NavigationDiscovery:
    service = getattr(request.app.state, "navigation_discovery", None)
    if service is None:
        service = NavigationDiscovery(_store(request))
        request.app.state.navigation_discovery = service
    return service


def _call(method, *args, **kwargs):
    try:
        return method(*args, **kwargs)
    except NavigationError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message, **exc.details}) from exc


def _model_values(body: BaseModel, *, exclude_unset: bool = True) -> dict[str, Any]:
    if hasattr(body, "model_dump"):
        return body.model_dump(exclude_unset=exclude_unset)
    return body.dict(exclude_unset=exclude_unset)


def _audit(request: Request, user: dict, action: str, detail: dict[str, Any]) -> None:
    app_db = getattr(request.app.state, "app_db", None)
    if app_db is not None and hasattr(app_db, "audit"):
        try:
            app_db.audit(user, action, detail)
        except Exception:
            # Audit failure must not corrupt navigation metadata operations.
            pass


@router.get("")
def get_navigation(request: Request, include_hidden: bool = Query(default=False), user=Depends(current_user)):
    if include_hidden and user.get("role") not in {"admin", "operator"}:
        raise HTTPException(status_code=403, detail={"code": "insufficient_permission", "message": "Hidden navigation cards require operator permission"})
    store = _store(request)
    return {
        "groups": _call(store.list_groups, include_hidden),
        "cards": _visible_cards(request, user, _call(store.list_cards, include_hidden)),
    }


@router.get("/groups")
def list_navigation_groups(request: Request, include_hidden: bool = Query(default=False), user=Depends(current_user)):
    if include_hidden and user.get("role") not in {"admin", "operator"}:
        raise HTTPException(status_code=403, detail={"code": "insufficient_permission", "message": "Hidden groups require operator permission"})
    return {"groups": _call(_store(request).list_groups, include_hidden)}


@router.post("/groups", status_code=201)
def create_navigation_group(body: GroupCreateBody, request: Request, user=Depends(require_role("admin"))):
    group = _call(_store(request).create_group, body.name, body.sort_order, body.visibility)
    _audit(request, user, "navigation.group.create", {"group_id": group["group_id"], "name": group["name"]})
    return {"group": group}


@router.patch("/groups/{group_id}")
def update_navigation_group(group_id: str, body: GroupUpdateBody, request: Request, user=Depends(require_role("admin"))):
    changes = _model_values(body, exclude_unset=True)
    group = _call(_store(request).update_group, group_id, changes)
    _audit(request, user, "navigation.group.update", {"group_id": group_id, "fields": sorted(changes)})
    return {"group": group}


@router.delete("/groups/{group_id}")
def delete_navigation_group(group_id: str, request: Request, user=Depends(require_role("admin"))):
    result = _call(_store(request).delete_group, group_id)
    _audit(request, user, "navigation.group.delete", result)
    return result


@router.get("/cards")
def list_navigation_cards(
    request: Request,
    include_hidden: bool = Query(default=False),
    group_id: str | None = Query(default=None, max_length=64),
    user=Depends(current_user),
):
    if include_hidden and user.get("role") not in {"admin", "operator"}:
        raise HTTPException(status_code=403, detail={"code": "insufficient_permission", "message": "Hidden navigation cards require operator permission"})
    return {"cards": _visible_cards(request, user, _call(_store(request).list_cards, include_hidden, group_id))}


@router.post("/cards", status_code=201)
def create_navigation_card(body: CardCreateBody, request: Request, user=Depends(require_role("admin"))):
    card = _call(_store(request).create_card, _normalize_access(_model_values(body, exclude_unset=False)))
    _audit(request, user, "navigation.card.create", {"card_id": card["card_id"], "card_type": card["card_type"]})
    return {"card": card}


@router.post("/cards/from-container", status_code=201)
def create_navigation_card_from_container(body: CardFromContainerBody, request: Request, user=Depends(require_role("admin"))):
    engine = getattr(request.app.state, "docker_engine", None)
    if engine is None:
        raise HTTPException(status_code=503, detail={"code": "docker_engine_unavailable", "message": "Docker Engine service is not initialized"})
    try:
        safe_id = engine.validate_container_id(body.container_id)
        inventory = engine.list_containers(200)
    except Exception as exc:
        code = getattr(exc, "code", "docker_engine_unavailable")
        message = getattr(exc, "public_message", "Docker Engine inventory is unavailable")
        raise HTTPException(status_code=503, detail={"code": code, "message": message}) from exc
    candidate = next((item for item in inventory.get("items", []) if item.get("id") == safe_id), None)
    if candidate is None:
        raise HTTPException(status_code=404, detail={"code": "container_not_found", "message": "Container was not found in the current Docker inventory"})
    labels = candidate.get("labels") if isinstance(candidate.get("labels"), dict) else {}
    suggested_url = None
    for key in ("qnap.monitoring.url", "com.qnap-monitoring.url"):
        value = labels.get(key)
        if isinstance(value, str) and value.strip():
            try:
                suggested_url = validate_http_url(value.strip(), "suggested_url")
            except NavigationError:
                suggested_url = None
            break
    names = candidate.get("names") if isinstance(candidate.get("names"), list) else []
    default_title = next((str(name) for name in names if isinstance(name, str) and name), safe_id[:12])
    for key in ("qnap.monitoring.title", "com.qnap-monitoring.title"):
        if isinstance(labels.get(key), str) and labels[key].strip():
            default_title = labels[key].strip()[:120]
            break
    suggested_group_id = body.group_id
    if suggested_group_id is None:
        for key in ("qnap.monitoring.group", "com.qnap-monitoring.group"):
            group_name = labels.get(key)
            if isinstance(group_name, str) and group_name.strip():
                match = next((item for item in _store(request).list_groups(include_hidden=True) if item["name"].casefold() == group_name.strip().casefold()), None)
                if match:
                    suggested_group_id = match["group_id"]
                break
    suggested_icon = body.icon_ref
    if suggested_icon is None:
        for key in ("qnap.monitoring.icon", "com.qnap-monitoring.icon"):
            if isinstance(labels.get(key), str) and labels[key].strip():
                try:
                    suggested_icon = validate_icon_ref(labels[key].strip())
                except NavigationError:
                    suggested_icon = None
                break
    hidden_by_label = any(str(labels.get(key, "")).strip().lower() in {"1", "true", "yes", "on"} for key in ("qnap.monitoring.hide", "com.qnap-monitoring.hide"))
    payload = {
        "card_type": "container",
        "node_id": "local",
        "container_id": safe_id,
        "title": body.title or default_title,
        "group_id": suggested_group_id,
        "icon_ref": suggested_icon,
        "internal_url": body.internal_url if body.internal_url is not None else suggested_url,
        "external_url": body.external_url,
        "url_source": "manual" if body.internal_url is not None or body.manual_lock else "auto",
        "manual_lock": body.manual_lock,
        "hidden": body.hidden or hidden_by_label,
        "sort_order": body.sort_order,
    }
    card = _call(_store(request).create_card, payload)
    _audit(request, user, "navigation.card.create_from_container", {"card_id": card["card_id"], "container_id": safe_id})
    return {"card": card, "source": "docker_inventory", "url_inference": "explicit_label_only"}


@router.patch("/cards/{card_id}")
def update_navigation_card(card_id: str, body: CardUpdateBody, request: Request, user=Depends(require_role("admin"))):
    values = _normalize_access(_model_values(body, exclude_unset=True))
    expected_updated_at = values.pop("expected_updated_at", None)
    card = _call(_store(request).update_card, card_id, values, expected_updated_at)
    _audit(request, user, "navigation.card.update", {"card_id": card_id, "fields": sorted(values)})
    return {"card": card}


@router.delete("/cards/{card_id}")
def delete_navigation_card(card_id: str, request: Request, user=Depends(require_role("admin"))):
    result = _call(_store(request).delete_card, card_id)
    _audit(request, user, "navigation.card.delete", result)
    return result


@router.get("/candidates")
def list_navigation_candidates(request: Request, limit: int = Query(default=200, ge=1, le=200), user=Depends(require_role("operator"))):
    engine = getattr(request.app.state, "docker_engine", None)
    return _discovery(request).candidates(engine, limit)


@router.post("/discovery/reconcile")
def reconcile_navigation_candidates(request: Request, limit: int = Query(default=200, ge=1, le=200), user=Depends(require_role("operator"))):
    engine = getattr(request.app.state, "docker_engine", None)
    return _discovery(request).candidates(engine, limit)

from app.api.navigation_icons import router as navigation_icons_router
router.include_router(navigation_icons_router)
