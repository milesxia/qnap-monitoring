from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.auth.dependencies import current_user, require_role
from app.config import settings
from app.services.address_policy import AddressPolicyService
from app.storage.address_policy_db import AddressPolicyError, AddressPolicyStore
from app.storage.navigation_db import NavigationStore


router = APIRouter(prefix="/api/navigation", tags=["navigation-addressing"])


class AddressPolicyUpdateBody(BaseModel):
    mode: str | None = None
    internal_host: str | None = Field(default=None, max_length=253)
    internal_scheme: str | None = None
    internal_cidrs: list[str] | None = None
    trusted_proxy_cidrs: list[str] | None = None
    external_base_url: str | None = Field(default=None, max_length=2048)
    lucky_enabled: bool | None = None
    lucky_base_url: str | None = Field(default=None, max_length=1024)
    lucky_token: str | None = Field(default=None, max_length=4096)
    clear_lucky_token: bool = False
    lucky_sync_interval_seconds: int | None = Field(default=None, ge=30, le=86400)


class LuckySyncBody(BaseModel):
    apply: bool = False


class InternalRefreshBody(BaseModel):
    apply: bool = False


class LuckyMappingBody(BaseModel):
    rule_key: str = Field(min_length=1, max_length=255)
    proxy_key: str = Field(min_length=1, max_length=255)
    domain: str = Field(min_length=1, max_length=255)


def _db_path(request: Request) -> Path:
    config = getattr(request.app.state, "config", None)
    return Path(getattr(config, "app_db", settings.app_db))


def _services(request: Request) -> tuple[AddressPolicyStore, NavigationStore, AddressPolicyService]:
    policy_store = getattr(request.app.state, "address_policy_store", None)
    navigation_store = getattr(request.app.state, "navigation_store", None)
    if navigation_store is None:
        navigation_store = NavigationStore(_db_path(request))
        request.app.state.navigation_store = navigation_store
    if policy_store is None:
        policy_store = AddressPolicyStore(_db_path(request))
        request.app.state.address_policy_store = policy_store
    service = getattr(request.app.state, "address_policy_service", None)
    if service is None:
        service = AddressPolicyService(policy_store, navigation_store)
        request.app.state.address_policy_service = service
    return policy_store, navigation_store, service


def _call(method, *args, **kwargs):
    try:
        return method(*args, **kwargs)
    except AddressPolicyError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message, **exc.details}) from exc


def _values(body: BaseModel) -> dict[str, Any]:
    if hasattr(body, "model_dump"):
        return body.model_dump(exclude_unset=True)
    return body.dict(exclude_unset=True)


def _audit(request: Request, user: dict, action: str, detail: dict[str, Any]) -> None:
    app_db = getattr(request.app.state, "app_db", None)
    if app_db is not None and hasattr(app_db, "audit"):
        try:
            app_db.audit(user, action, detail)
        except Exception:
            pass


@router.get("/address-policy/{node_id}")
def get_address_policy(node_id: str, request: Request, user=Depends(current_user)):
    policy_store, _, _ = _services(request)
    return {"policy": _call(policy_store.get_policy, node_id)}


@router.put("/address-policy/{node_id}")
def update_address_policy(node_id: str, body: AddressPolicyUpdateBody, request: Request, user=Depends(require_role("admin"))):
    policy_store, _, _ = _services(request)
    changes = _values(body)
    policy = _call(policy_store.update_policy, node_id, changes)
    _audit(request, user, "navigation.address_policy.update", {
        "node_id": node_id,
        "fields": sorted(key for key in changes if key not in {"lucky_token"}),
        "lucky_token_updated": bool(changes.get("lucky_token")),
        "lucky_token_cleared": bool(changes.get("clear_lucky_token")),
    })
    return {"policy": policy}


@router.post("/lucky/test")
def test_lucky_connection(request: Request, user=Depends(require_role("admin"))):
    _, _, service = _services(request)
    result = _call(service.test_lucky)
    _audit(request, user, "navigation.lucky.test", {"ok": bool(result.get("ok"))})
    return result


@router.get("/lucky/rules")
def list_lucky_rules(request: Request, user=Depends(require_role("operator"))):
    policy_store, _, _ = _services(request)
    rules = policy_store.list_lucky_rules()
    return {"rules": rules, "count": len(rules)}


@router.post("/lucky/sync")
def sync_lucky_rules(body: LuckySyncBody, request: Request, user=Depends(require_role("admin"))):
    _, _, service = _services(request)
    result = _call(service.sync_lucky, apply=body.apply)
    _audit(request, user, "navigation.lucky.sync", {
        "apply": body.apply,
        "rules_received": result.get("rules_received", 0),
        "updated": result.get("updated", 0),
        "updates_proposed": result.get("updates_proposed", 0),
    })
    return result


@router.get("/lucky/mappings")
def list_lucky_mappings(request: Request, user=Depends(require_role("operator"))):
    policy_store, _, _ = _services(request)
    mappings = policy_store.list_mappings()
    return {"mappings": mappings, "count": len(mappings)}


@router.put("/lucky/mappings/{card_id}")
def put_lucky_mapping(card_id: str, body: LuckyMappingBody, request: Request, user=Depends(require_role("admin"))):
    policy_store, _, _ = _services(request)
    mapping = _call(policy_store.set_mapping, card_id, body.rule_key, body.proxy_key, body.domain)
    _audit(request, user, "navigation.lucky.mapping.set", {"card_id": card_id, "rule_key": body.rule_key, "proxy_key": body.proxy_key, "domain": body.domain})
    return {"mapping": mapping}


@router.delete("/lucky/mappings/{card_id}")
def delete_lucky_mapping(card_id: str, request: Request, user=Depends(require_role("admin"))):
    policy_store, _, _ = _services(request)
    deleted = policy_store.delete_mapping(card_id)
    _audit(request, user, "navigation.lucky.mapping.delete", {"card_id": card_id, "deleted": deleted})
    return {"deleted": deleted, "card_id": card_id}


@router.post("/addressing/refresh-internal")
def refresh_internal_addresses(body: InternalRefreshBody, request: Request, user=Depends(require_role("admin"))):
    _, _, service = _services(request)
    engine = getattr(request.app.state, "docker_engine", None)
    result = _call(service.refresh_internal_urls, engine, apply=body.apply)
    _audit(request, user, "navigation.addressing.refresh_internal", {"apply": body.apply, "updated": result.get("updated", 0), "proposed": result.get("updates_proposed", 0)})
    return result


@router.get("/cards/{card_id}/resolved-url")
def resolve_navigation_card_url(card_id: str, request: Request, user=Depends(current_user)):
    from app.api.navigation import _store as navigation_store, card_visible_to
    try:
        card = navigation_store(request).get_card(card_id)
    except Exception:
        card = None
    if card is not None and not card_visible_to(card, user):
        # Same answer as an unknown card, so restricted cards cannot be probed.
        raise HTTPException(status_code=404, detail={"code": "card_not_found", "message": "Navigation card was not found"})
    _, _, service = _services(request)
    peer_ip = request.client.host if request.client else None
    forwarded_for = request.headers.get("x-forwarded-for")
    return _call(service.resolve_url, card_id, peer_ip=peer_ip, forwarded_for=forwarded_for)
