"""Automatic container cards: settings, scan now, and the background loop."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.auth.dependencies import require_role

router = APIRouter(prefix="/api/navigation/auto-cards", tags=["navigation"])


class AutoCardSettings(BaseModel):
    enabled: bool | None = None
    scan_interval_seconds: int | None = Field(default=None, ge=60, le=3600)
    group_mode: str | None = Field(default=None, pattern="^(purpose|project|single)$")
    group_name: str | None = Field(default=None, min_length=1, max_length=64)
    remote_nodes: bool | None = None


def build_service(app: Any, settings: Any):
    from app.services import protected_containers
    from app.services.auto_container_cards import AutoContainerCards
    from app.services.navigation_reconciliation import NavigationReconciliation
    from app.storage.navigation_db import NavigationStore, register_remote_nodes
    from app.storage.navigation_discovery_db import NavigationDiscoveryStore
    from app.storage.navigation_identity_db import NavigationIdentityStore

    state = app.state
    db_path = settings.app_db
    navigation = getattr(state, "navigation_store", None) or NavigationStore(db_path)
    state.navigation_store = navigation
    reconciliation = getattr(state, "navigation_reconciliation", None)
    if reconciliation is None:
        discovery = getattr(state, "navigation_discovery_store", None) or NavigationDiscoveryStore(db_path)
        identity = getattr(state, "navigation_identity_store", None) or NavigationIdentityStore(db_path)
        state.navigation_discovery_store, state.navigation_identity_store = discovery, identity
        reconciliation = NavigationReconciliation(discovery, navigation, identity)
        state.navigation_reconciliation = reconciliation

    def remote_ids():
        manager = getattr(state, "remote_node_manager", None)
        return {node["node_id"] for node in manager.list_nodes()} if manager is not None else set()

    register_remote_nodes(remote_ids)

    def address_store():
        store = getattr(state, "address_policy_store", None)
        if store is None:
            from app.storage.address_policy_db import AddressPolicyStore
            store = AddressPolicyStore(db_path)
            state.address_policy_store = store
        return store

    return AutoContainerCards(
        state.app_db, db_path, navigation, reconciliation,
        engine_getter=lambda: getattr(state, "docker_engine", None),
        remote_manager_getter=lambda: getattr(state, "remote_node_manager", None),
        address_store_getter=address_store,
        protected_names_getter=lambda: protected_containers.names(state.app_db),
    )


def install(app: Any, settings: Any) -> None:
    previous = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application):
        async with previous(application):
            service = None
            try:
                service = build_service(application, settings)
                application.state.auto_container_cards = service
                service.start()
            except Exception as exc:
                application.state.auto_container_cards = None
                application.state.auto_container_cards_error = type(exc).__name__
            try:
                yield
            finally:
                if service is not None:
                    await service.stop()

    app.router.lifespan_context = lifespan
    app.include_router(router)


def _service(request: Request):
    service = getattr(request.app.state, "auto_container_cards", None)
    if service is None:
        raise HTTPException(status_code=503, detail={"code": "auto_cards_unavailable", "message": "自动容器卡片功能不可用。"})
    return service


@router.get("")
def get_settings(request: Request, user=Depends(require_role("admin"))):
    service = _service(request)
    return {"settings": service.settings(), "last_result": service.last_result}


@router.put("")
def put_settings(body: AutoCardSettings, request: Request, user=Depends(require_role("admin"))):
    service = _service(request)
    saved = service.save_settings(body.dict(exclude_none=True))
    request.app.state.app_db.audit(user, "navigation_auto_cards_settings", saved)
    return {"settings": saved, "last_result": service.last_result}


@router.post("/scan")
async def scan_now(request: Request, user=Depends(require_role("admin"))):
    service = _service(request)
    result = await asyncio.to_thread(service.scan)
    return {"settings": service.settings(), "last_result": result}
