"""The service desktop: visible cards with live integration data, and per-user layouts."""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from app.api.navigation import _store as navigation_store, card_visible_to
from app.auth.dependencies import current_user
from app.config import settings
from app.services import app_catalog, service_panels
from app.services.integration_engine.http import IntegrationError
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


def _unconnected(request: Request, cards: list[dict[str, Any]], user: dict[str, Any]) -> list[dict[str, Any]]:
    """Services that run here but have no account yet, so that an administrator learns what connecting them adds."""
    manager = getattr(request.app.state, "integration_manager", None)
    if manager is None or user.get("role") != "admin" or user.get("display_link_id"):
        return []
    known = {item.get("provider_id") for item in manager.list_instances()}
    found: dict[str, dict[str, Any]] = {}
    for card in cards:
        provider = service_panels.card_provider(card)
        if provider and provider not in known:
            found.setdefault(provider, {"provider_id": provider, "name": card.get("title"), "url": card.get("internal_url") or ""})
    return list(found.values())


def _private(widget: dict[str, Any]) -> dict[str, Any]:
    """Who is watching on which device, and lists that name people or files, are for the people who run the
    panel, not for a wall screen or a guest."""
    result = {**widget, "rows": [], "notes": [], "empty": "" if widget.get("kind") == "service" else widget.get("empty")} if widget.get("private") else widget
    return {**result, "sessions": [{**row, "user": "", "device": ""} for row in widget["sessions"]]} if widget.get("sessions") else result


def _live(request: Request, cards: list[dict[str, Any]], user: dict[str, Any]) -> dict[str, Any]:
    manager = getattr(request.app.state, "integration_manager", None)
    if manager is None:
        return {}
    instances = {item["instance_id"]: item for item in manager.list_instances()}
    wanted = service_panels.links(cards, instances)
    if not wanted:
        return {}
    providers = {item["id"]: item for item in manager.catalog()}
    viewer_key = f"user:{user.get('id')}"
    live = {}
    shown: set[str] = set()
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
        # Two tiles can stand for one service (its container and its address); the first gets the large card.
        if instance_id not in shown:
            widget = manager.widget(instance, data)
            if widget is not None:
                shown.add(instance_id)
                error = ((state.get("snapshot") or {}).get("error") or {}).get("message")
                manages = user.get("role") in {"operator", "admin"} and not user.get("display_link_id")
                live[card_id]["widget"] = {**(widget if manages else _private(widget)), "error": error if state.get("state") == "offline" else None,
                                           "can_control": manages}
    return live


@router.get("/api/desktop")
def desktop(request: Request, fresh: bool = Query(False), user=Depends(current_user)):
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
    status = getattr(request.app.state, "container_status", None)
    if fresh and status is not None:
        status.forget_lists()
    return {"groups": groups, "cards": cards, "live": _live(request, cards, user),
            "containers": _containers(request, cards), "nodes": _nodes(request, cards),
            "others": _others(request, store, user), "operations": _operations(request, user),
            "unconnected": _unconnected(request, cards, user)}


@router.get("/api/desktop/images/{instance_id}/{token}")
def service_image(instance_id: str, token: str, request: Request, user=Depends(current_user)):
    """A poster for a service card. Only pictures of the service's newest reading can be asked for,
    and only by someone who can see a tile of that service."""
    manager = getattr(request.app.state, "integration_manager", None)
    cards = [card for card in navigation_store(request).list_cards(False) if card_visible_to(card, user)]
    instances = {item["instance_id"]: item for item in manager.list_instances()} if manager else {}
    if instance_id not in service_panels.links(cards, instances).values():
        raise HTTPException(404, detail={"code": "image_not_found", "message": "没有这张图片。"})
    try:
        kind, body = manager.picture(instance_id, token)
    except IntegrationError as exc:
        raise HTTPException(exc.status_code, detail={"code": exc.code, "message": str(exc)}) from exc
    return Response(body, media_type=kind, headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff",
                                                    "Content-Security-Policy": "default-src 'none'; sandbox"})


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


def _operations(request: Request, user: dict[str, Any]) -> dict[str, Any]:
    """Whether this person may start and stop containers here, and on other nodes."""
    allowed = user.get("role") in {"operator", "admin"} and not user.get("display_link_id")
    engine = getattr(request.app.state, "docker_engine", None)
    manager = getattr(request.app.state, "remote_node_manager", None)
    nodes = ["local"] if allowed and engine is not None and engine.enabled and engine.mutations_enabled else []
    if allowed and manager is not None and str(os.getenv("QNAP_REMOTE_MUTATIONS_ENABLED", "")).lower() in {"1", "true", "yes", "on"}:
        try:
            nodes += [node["node_id"] for node in manager.list_nodes() if node.get("mutations_enabled")]
        except Exception:
            pass
    return {"allowed": allowed, "nodes": nodes}


def _others(request: Request, store: Any, user: dict[str, Any]) -> list[dict[str, Any]]:
    """Containers without a tile, so that a stopped one can be found and started again. People who arrange
    their tiles by hand, or removed one on purpose, are not shown them again."""
    from app.services import protected_containers
    from app.services.docker_container_ops import is_management_container
    status = getattr(request.app.state, "container_status", None)
    auto = getattr(request.app.state, "auto_container_cards", None)
    if status is None or auto is None or user.get("display_link_id"):
        return []
    try:
        if not auto.settings()["enabled"]:
            return []
        found = status.without_card(store.list_cards(True))
        ignored = {item["container_id"] for item in auto.reconciliation.list_candidates(lifecycle_state="ignored")}
    except Exception:
        return []
    secret = frozenset() if protected_containers.is_admin(user) else frozenset(name.casefold() for name in protected_containers.names(request.app.state.app_db))
    result = []
    for item in found:
        if item["id"] in ignored or str(item["name"]).casefold() in secret or (item["node_id"] == "local" and is_management_container(item["id"], item["name"])):
            continue
        known = app_catalog.match(item["name"], item["image"]) or {}
        look = app_catalog.look({"title": item["name"], "card_type": "container", "icon_ref": known.get("icon_ref"), "settings": {"auto": {"image": item["image"]}}})
        result.append({**item, "title": known.get("title") or item["name"], "look": look})
    return result[:120]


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
