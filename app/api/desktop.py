"""The service desktop: visible cards with live integration data, and per-user layouts."""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.api.navigation import _store as navigation_store, card_visible_to
from app.auth.dependencies import current_user
from app.config import settings
from app.services import app_catalog
from app.storage.layout_db import LayoutError, LayoutStore

router = APIRouter(tags=["desktop"])

# Snapshot keys that describe the connection rather than the service.
_META_FIELDS = {"state", "observed_at", "latency_ms", "health", "version"}
MAX_LIVE_FIELDS = 4


class LayoutBody(BaseModel):
    layout: dict[str, Any]
    expected_updated_at: int | None = Field(default=None, ge=0)


def _layouts(request: Request) -> LayoutStore:
    store = getattr(request.app.state, "layout_store", None)
    if store is None:
        db = getattr(request.app.state, "app_db", None)
        store = LayoutStore(getattr(db, "path", None) or settings.app_db)
        request.app.state.layout_store = store
    return store


def _layout_call(method, *args, **kwargs):
    try:
        return method(*args, **kwargs)
    except LayoutError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc


def _live(request: Request, cards: list[dict[str, Any]], user: dict[str, Any]) -> dict[str, Any]:
    manager = getattr(request.app.state, "integration_manager", None)
    wanted = {card["card_id"]: (card.get("settings") or {}).get("integration_instance_id") for card in cards}
    wanted = {card_id: instance_id for card_id, instance_id in wanted.items() if isinstance(instance_id, str) and instance_id}
    if manager is None or not wanted:
        return {}
    instances = {item["instance_id"]: item for item in manager.list_instances()}
    providers = {item["id"]: item for item in manager.catalog()}
    viewer_key = f"user:{user.get('id')}"
    live = {}
    for card_id, instance_id in wanted.items():
        instance = instances.get(instance_id)
        if not instance or not instance.get("enabled"):
            continue
        try:
            # The desktop is open, so keep this instance polling while it is viewed.
            manager.mark_visible(instance_id, viewer_key, True, 90)
        except Exception:
            pass
        state = instance.get("snapshot_state") or {}
        data = ((state.get("snapshot") or {}).get("data")) or {}
        provider = providers.get(instance.get("provider_id"), {})
        fields = []
        for field in provider.get("fields", []):
            if field["key"] in _META_FIELDS or data.get(field["key"]) in (None, "", [], {}):
                continue
            if isinstance(data.get(field["key"]), (dict, list)):
                continue
            fields.append({"key": field["key"], "label": field["label"], "value": data[field["key"]],
                           "value_type": field["value_type"], "unit": field.get("unit")})
            if len(fields) >= MAX_LIVE_FIELDS:
                break
        live[card_id] = {"instance_id": instance_id, "state": state.get("state", "unknown"),
                         "observed_at": state.get("last_success_at") or None, "fields": fields}
    return live


@router.get("/api/desktop")
def desktop(request: Request, user=Depends(current_user)):
    store = navigation_store(request)
    groups = store.list_groups(False)
    shown = {group["group_id"] for group in groups}
    # Cards in a hidden group are hidden with it.
    cards = [card for card in store.list_cards(False)
             if card_visible_to(card, user) and (not card.get("group_id") or card["group_id"] in shown)]
    from app.services import protected_containers
    if not protected_containers.is_admin(user):
        cards = protected_containers.filter_cards(cards, request.app.state.app_db, getattr(request.app.state, "docker_engine", None))
    cards = [{**card, "look": app_catalog.look(card)} for card in cards]
    return {"groups": groups, "cards": cards, "live": _live(request, cards, user),
            "containers": _containers(request, cards), "nodes": _nodes(request, cards)}


def _nodes(request: Request, cards: list[dict[str, Any]]) -> dict[str, Any]:
    """Node monitor cards: the node's state, newest figures and the last hour of CPU and memory."""
    import time
    from app.services.remote_nodes.metrics import summary
    manager = getattr(request.app.state, "remote_node_manager", None)
    sampler = getattr(request.app.state, "container_status", None)
    result: dict[str, Any] = {}
    for card in cards:
        monitor = (card.get("settings") or {}).get("node_monitor") if isinstance(card.get("settings"), dict) else None
        node_id = monitor.get("node_id") if isinstance(monitor, dict) else None
        if not isinstance(node_id, str) or not node_id:
            continue
        if manager is None:
            result[card["card_id"]] = {"missing": True}
            continue
        try:
            node = manager.get_node(node_id)
            points = manager.store.metrics(node_id, int(time.time()) - 3600)
        except Exception:
            result[card["card_id"]] = {"missing": True}
            continue
        if node.get("transport") != "agent" and sampler is not None:
            sampler.want_node(node_id)

        def percent(point, used, total):
            return round(point[used] / point[total] * 100, 1) if point.get(used) is not None and point.get(total) else None

        result[card["card_id"]] = {
            "node_id": node_id, "name": node.get("name"), "status": node.get("status"), "transport": node.get("transport"),
            "latest": summary(points),
            "cpu": [point.get("cpu") for point in points[-40:]],
            "memory": [percent(point, "mem_used", "mem_total") for point in points[-40:]],
        }
    return result


def _containers(request: Request, cards: list[dict[str, Any]]) -> dict[str, Any]:
    service = getattr(request.app.state, "container_status", None)
    if service is None:
        return {}
    try:
        return service.for_cards(cards)
    except Exception:
        return {}


def install_container_status(app: Any) -> None:
    """Start the container status sampler with the app; it idles until the home page asks."""
    from app.services.container_status import ContainerStatus

    previous = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application):
        async with previous(application):
            state = application.state
            service = ContainerStatus(lambda: getattr(state, "docker_engine", None),
                                      lambda: getattr(state, "remote_node_manager", None))
            state.container_status = service
            service.start()
            try:
                yield
            finally:
                await service.stop()

    app.router.lifespan_context = lifespan


@router.get("/api/layouts/{page}")
def get_layout(page: str, request: Request, device: str = Query("desktop"), mode: str = Query("default"),
               user=Depends(current_user)):
    found = _layout_call(_layouts(request).get, user["id"], page, device, mode)
    return found or {"layout": None, "updated_at": None}


@router.put("/api/layouts/{page}")
def put_layout(page: str, body: LayoutBody, request: Request, device: str = Query("desktop"),
               mode: str = Query("default"), user=Depends(current_user)):
    return _layout_call(_layouts(request).save, user["id"], page, device, mode, body.layout, body.expected_updated_at)


@router.delete("/api/layouts/{page}")
def delete_layout(page: str, request: Request, device: str = Query("desktop"), mode: str = Query("default"),
                  user=Depends(current_user)):
    return {"deleted": _layout_call(_layouts(request).delete, user["id"], page, device, mode)}
