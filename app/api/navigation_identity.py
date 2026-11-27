from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.auth.dependencies import require_role
from app.config import settings
from app.services.navigation_identity import NavigationIdentityService
from app.services.navigation_identity_monitor import NavigationIdentityMonitor
from app.storage.navigation_identity_db import NavigationIdentityError, NavigationIdentityStore

@asynccontextmanager
async def identity_monitor_lifespan(app):
    """Run after the existing application lifespan has initialized app.state.

    APIRouter lifespan composition avoids editing or replacing the application's
    lifecycle. A V3 ModuleRegistry-owned monitor remains owned by that registry.
    """
    existing = getattr(app.state, "navigation_identity_monitor", None)
    if existing is not None:
        yield
        return
    config = getattr(app.state, "config", None)
    monitor = NavigationIdentityMonitor(
        getattr(app.state, "docker_engine", None),
        Path(getattr(config, "app_db", settings.app_db)),
    )
    app.state.navigation_identity_monitor = monitor
    try:
        await monitor.start()
        yield
    finally:
        try:
            await monitor.stop()
        finally:
            # Allow another lifespan (e.g. a test or an application reload) to
            # create a fresh worker instead of retaining a stopped instance.
            if getattr(app.state, "navigation_identity_monitor", None) is monitor:
                delattr(app.state, "navigation_identity_monitor")


router = APIRouter(
    prefix="/api/navigation/identity", tags=["navigation-identity"],
    lifespan=identity_monitor_lifespan,
)


class BindBody(BaseModel):
    identity_key: str = Field(min_length=1, max_length=191)
    identity_source: str = Field(pattern="^(app_label|compose|manual|container_metadata)$")
    expected_container_id: str = Field(pattern="^[a-fA-F0-9]{64}$")


class RebindBody(BaseModel):
    expected_old_container_id: str = Field(pattern="^[a-fA-F0-9]{64}$")
    new_container_id: str = Field(pattern="^[a-fA-F0-9]{64}$")
    confirm: bool = False


def _db_path(request: Request) -> Path:
    config = getattr(request.app.state, "config", None)
    return Path(getattr(config, "app_db", settings.app_db))


def _service(request: Request) -> NavigationIdentityService:
    service = getattr(request.app.state, "navigation_identity_service", None)
    if service is not None:
        return service
    store = getattr(request.app.state, "navigation_identity_store", None)
    if store is None:
        store = NavigationIdentityStore(_db_path(request))
        request.app.state.navigation_identity_store = store
    service = NavigationIdentityService(store, getattr(request.app.state, "docker_engine", None))
    request.app.state.navigation_identity_service = service
    return service


def _call(method, *args, **kwargs):
    try:
        return method(*args, **kwargs)
    except NavigationIdentityError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc


def _audit(request: Request, user: dict[str, Any], action: str, detail: dict[str, Any]) -> None:
    app_db = getattr(request.app.state, "app_db", None)
    if app_db is not None and hasattr(app_db, "audit"):
        try:
            app_db.audit(user, action, detail)
        except Exception:
            pass


@router.get("/bindings")
def list_identity_bindings(
    request: Request,
    limit: int = Query(default=200, ge=1, le=500),
    user=Depends(require_role("operator")),
):
    items = _service(request).store.list_bindings(limit)
    return {"items": items, "count": len(items)}


@router.get("/cards/{card_id}/history")
def list_card_identity_history(
    card_id: str,
    request: Request,
    limit: int = Query(default=100, ge=1, le=200),
    user=Depends(require_role("operator")),
):
    return {"items": _service(request).store.list_history(card_id, limit)}


@router.put("/cards/{card_id}/bind")
def bind_card_identity(card_id: str, body: BindBody, request: Request, user=Depends(require_role("admin"))):
    result = _call(
        _service(request).bind_card,
        card_id,
        body.identity_key,
        body.identity_source,
        expected_container_id=body.expected_container_id,
    )
    _audit(request, user, "navigation.identity.bind", {
        "card_id": card_id, "identity_source": body.identity_source,
    })
    return {"binding": result}


@router.post("/cards/{card_id}/rebind")
def rebind_card_container(card_id: str, body: RebindBody, request: Request, user=Depends(require_role("admin"))):
    result = _call(
        _service(request).rebind_confirmed,
        card_id,
        body.expected_old_container_id,
        body.new_container_id,
        confirm=body.confirm,
    )
    _audit(request, user, "navigation.identity.rebind", {
        "card_id": card_id,
        "old_container_id": body.expected_old_container_id.lower(),
        "new_container_id": body.new_container_id.lower(),
        "result": result.get("status"),
    })
    return {"result": result}


@router.post("/reconcile")
def reconcile_container_identities(request: Request, user=Depends(require_role("operator"))):
    result = _service(request).reconcile_engine_inventory()
    if result.get("status") == "complete" and (result.get("bound") or result.get("rebound")):
        _audit(request, user, "navigation.identity.reconcile", {
            "bound": result.get("bound", 0), "rebound": result.get("rebound", 0),
            "ambiguous": result.get("ambiguous", 0), "conflicts": result.get("conflicts", 0),
        })
    return result


@router.get("/status")
def identity_monitor_status(request: Request, user=Depends(require_role("operator"))):
    monitor = getattr(request.app.state, "navigation_identity_monitor", None)
    if monitor is None:
        return {"state": "not_started", "running": False, "docker_access": "read_only_inventory", "modifies_other_container_yaml": False}
    return monitor.healthcheck()
