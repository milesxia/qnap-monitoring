from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.auth.dependencies import current_user, require_role
from app.config import settings
from app.services.navigation_reconciliation import NavigationReconciliation
from app.storage.navigation_db import NavigationError, NavigationStore
from app.storage.navigation_discovery_db import DiscoveryStateError, NavigationDiscoveryStore
from app.storage.navigation_identity_db import NavigationIdentityStore

router = APIRouter(prefix="/api/navigation/discovery-state", tags=["navigation-discovery"])


class ReconcileBody(BaseModel):
    apply: bool = False
    limit: int = Field(default=200, ge=1, le=200)


class AcceptBody(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    group_id: str | None = Field(default=None, max_length=64)
    icon_ref: str | None = Field(default=None, max_length=512)
    internal_url: str | None = Field(default=None, max_length=2048)
    external_url: str | None = Field(default=None, max_length=2048)
    manual_lock: bool | None = None
    hidden: bool | None = None
    sort_order: int | None = Field(default=None, ge=-100000, le=100000)


def _db_path(request: Request) -> Path:
    config = getattr(request.app.state, "config", None)
    return Path(getattr(config, "app_db", settings.app_db))


def _service(request: Request) -> NavigationReconciliation:
    service = getattr(request.app.state, "navigation_reconciliation", None)
    if service is None:
        db_path = _db_path(request)
        navigation = getattr(request.app.state, "navigation_store", None)
        if navigation is None:
            navigation = NavigationStore(db_path)
            request.app.state.navigation_store = navigation
        discovery = getattr(request.app.state, "navigation_discovery_store", None)
        if discovery is None:
            discovery = NavigationDiscoveryStore(db_path)
            request.app.state.navigation_discovery_store = discovery
        identity = getattr(request.app.state, "navigation_identity_store", None)
        if identity is None:
            identity = NavigationIdentityStore(db_path)
            request.app.state.navigation_identity_store = identity
        service = NavigationReconciliation(discovery, navigation, identity)
        request.app.state.navigation_reconciliation = service
    return service


def _call(method, *args, **kwargs):
    try:
        return method(*args, **kwargs)
    except (DiscoveryStateError, NavigationError) as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc


def _audit(request: Request, user: dict[str, Any], action: str, detail: dict[str, Any]) -> None:
    app_db = getattr(request.app.state, "app_db", None)
    if app_db is not None and hasattr(app_db, "audit"):
        try:
            app_db.audit(user, action, detail)
        except Exception:
            pass


def _body_values(body: BaseModel) -> dict[str, Any]:
    if hasattr(body, "model_dump"):
        return body.model_dump(exclude_unset=True, exclude_none=True)
    return body.dict(exclude_unset=True, exclude_none=True)


@router.get("/candidates")
def list_discovery_candidates(
    request: Request,
    lifecycle_state: str | None = Query(default=None, max_length=16),
    presence_state: str | None = Query(default=None, max_length=16),
    limit: int = Query(default=200, ge=1, le=200),
    user=Depends(require_role("operator")),
):
    items = _call(_service(request).list_candidates, lifecycle_state=lifecycle_state, presence_state=presence_state, limit=limit)
    return {"items": items, "count": len(items)}


@router.post("/reconcile")
def reconcile_discovery(body: ReconcileBody, request: Request, user=Depends(require_role("operator"))):
    engine = getattr(request.app.state, "docker_engine", None)
    result = _call(_service(request).reconcile, engine, apply=body.apply, limit=body.limit)
    if body.apply and result.get("available"):
        _audit(request, user, "navigation.discovery.reconcile", {
            "inserted": result.get("inserted", 0), "updated": result.get("updated", 0),
            "marked_missing": result.get("marked_missing", 0), "count": result.get("count", 0),
        })
    return result


@router.post("/candidates/{candidate_id}/accept", status_code=201)
def accept_discovery_candidate(candidate_id: str, body: AcceptBody, request: Request, user=Depends(require_role("admin"))):
    result = _call(_service(request).accept, candidate_id, _body_values(body))
    _audit(request, user, "navigation.discovery.accept", {
        "candidate_id": candidate_id, "card_id": result.get("card", {}).get("card_id"),
        "already_configured": bool(result.get("already_configured")),
    })
    return result


@router.post("/candidates/{candidate_id}/ignore")
def ignore_discovery_candidate(candidate_id: str, request: Request, user=Depends(require_role("operator"))):
    candidate = _call(_service(request).ignore, candidate_id)
    _audit(request, user, "navigation.discovery.ignore", {"candidate_id": candidate_id})
    return {"candidate": candidate}


@router.post("/candidates/{candidate_id}/reopen")
def reopen_discovery_candidate(candidate_id: str, request: Request, user=Depends(require_role("operator"))):
    candidate = _call(_service(request).reopen, candidate_id)
    _audit(request, user, "navigation.discovery.reopen", {"candidate_id": candidate_id})
    return {"candidate": candidate}
