# T07.1 integration API
from __future__ import annotations

import hashlib
import ipaddress

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.api.navigation import _store as navigation_store
from app.auth.dependencies import require_role
from app.services import service_panels
from app.services.integration_engine.http import IntegrationError
from app.services.integration_engine.panels import PANELS, ready as panel_ready

router = APIRouter(prefix="/api/integrations", tags=["integrations"])


def manager(request: Request):
    value = getattr(request.app.state, "integration_manager", None)
    if value is None:
        raise HTTPException(503, detail={"code": "integration_manager_unavailable", "message": "集成服务不可用。"})
    return value


def translate_error(exc: IntegrationError, **more):
    raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": str(exc), "error_code": exc.shown, **more})


class InstanceCreate(BaseModel):
    provider_id: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=100)
    base_url: str = Field(default="", max_length=2048)
    credentials: dict = Field(default_factory=dict)
    settings: dict = Field(default_factory=dict)
    enabled: bool = True
    poll_interval: int = Field(default=60, ge=5, le=600)
    poll_when_hidden: bool = False


class InstanceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    base_url: str | None = Field(default=None, max_length=2048)
    credentials: dict | None = None
    settings: dict | None = None
    enabled: bool | None = None
    poll_interval: int | None = Field(default=None, ge=5, le=600)
    poll_when_hidden: bool | None = None


class VisibilityInput(BaseModel):
    visible: bool
    ttl_seconds: int = Field(default=90, ge=15, le=300)
    client_id: str = Field(default="default", min_length=1, max_length=80)


class ActionInput(BaseModel):
    payload: dict = Field(default_factory=dict)


@router.get("/catalog")
def get_catalog(request: Request, user=Depends(require_role("operator"))):
    return {"items": manager(request).catalog()}


class PanelInput(BaseModel):
    provider_id: str = Field(default="", max_length=80)
    name: str | None = Field(default=None, max_length=100)
    base_url: str = Field(default="", max_length=2048)
    credentials: dict = Field(default_factory=dict)
    container: str | None = Field(default=None, max_length=255)
    verify_tls: bool | None = None
    entities: str | None = Field(default=None, max_length=2000)

    def options(self) -> dict:
        return {key: value for key, value in (("container", self.container), ("verify_tls", self.verify_tls), ("entities", self.entities)) if value is not None}


class SwitchInput(BaseModel):
    enabled: bool


def _nas_address(request: Request) -> str:
    """The address the panel reaches this NAS at: what the address settings say, else the one in the browser."""
    cards = getattr(request.app.state, "auto_container_cards", None)
    found = cards._internal_host()[0] if cards is not None else ""
    if found:
        return found
    host = request.url.hostname or ""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return ""
    return host if address.is_private and not address.is_loopback else ""


@router.get("/panels")
def list_panels(request: Request, user=Depends(require_role("operator"))):
    """The switches: services running here first, then everything else that can show a panel."""
    return service_panels.rows(manager(request), getattr(request.app.state, "docker_engine", None), _nas_address(request))


def _attempt(body: PanelInput) -> dict:
    return {**body.model_dump(exclude={"container", "verify_tls", "entities"}), "settings": body.options()}


async def _test(body: PanelInput, request: Request, instance_id: str | None, failure: IntegrationError | None = None) -> dict:
    engine = manager(request)
    stored = engine.store.get_runtime_instance(instance_id) if instance_id else None
    provider_id = (stored or {}).get("provider_id") or body.provider_id
    name = body.container or ((stored or {}).get("settings") or {}).get("container")

    def others() -> list[str]:
        return service_panels.other_addresses(getattr(request.app.state, "docker_engine", None), navigation_store(request).list_cards(True), provider_id, name, _nas_address(request))

    return await engine.test(_attempt(body), instance_id, others, failure)


async def _connect(body: PanelInput, request: Request, user: dict, instance_id: str | None):
    try:
        instance = await manager(request).connect(_attempt(body), instance_id)
    except IntegrationError as exc:
        # The form shows where it stopped, without another click.
        try:
            report = await _test(body, request, instance_id, exc) if exc.code not in {"credentials_required", "instance_not_found", "unsupported_provider"} else None
        except IntegrationError:
            report = None
        translate_error(exc, report=report)
    service_panels.show_tile(navigation_store(request), manager(request), instance)
    request.app.state.app_db.audit(user, "integration.panel", {"provider_id": instance["provider_id"], "enabled": True})
    return {"instance_id": instance["instance_id"], "state": (instance.get("snapshot_state") or {}).get("state"), "latency_ms": (instance.get("snapshot_state") or {}).get("latency_ms")}


@router.post("/panels/test")
async def test_panel(body: PanelInput, request: Request, instance_id: str | None = None, user=Depends(require_role("admin"))):
    """Tries the address and key of the form step by step; nothing is stored."""
    try:
        return await _test(body, request, instance_id)
    except IntegrationError as exc:
        translate_error(exc)


@router.post("/panels")
async def connect_panel(body: PanelInput, request: Request, user=Depends(require_role("admin"))):
    """Switches a panel on for the first time; nothing is stored when the service does not answer."""
    return await _connect(body, request, user, None)


@router.put("/panels/{instance_id}")
async def change_panel(instance_id: str, body: PanelInput, request: Request, user=Depends(require_role("admin"))):
    return await _connect(body, request, user, instance_id)


@router.post("/panels/{instance_id}/switch")
async def switch_panel(instance_id: str, body: SwitchInput, request: Request, user=Depends(require_role("admin"))):
    """The slider of a service that is already connected. Off keeps the address and the key."""
    engine = manager(request)
    stored = engine.store.get_runtime_instance(instance_id)
    if not stored or stored["provider_id"] not in PANELS:
        raise HTTPException(404, detail={"code": "instance_not_found", "message": "没有找到这个集成实例。"})
    if body.enabled and not panel_ready(stored["provider_id"], stored.get("credentials") or {}):
        raise HTTPException(422, detail={"code": "credentials_required", "message": "请先填写密钥或账号。"})
    navigation, problem = navigation_store(request), None
    instance = engine.update_instance(instance_id, {"enabled": body.enabled})
    if body.enabled:
        service_panels.show_tile(navigation, engine, instance)
        try:
            await engine.refresh(instance_id, reason="manual")
        except IntegrationError as exc:
            problem = {"code": exc.code, "message": str(exc), "error_code": exc.shown}  # it stays on: the service may only be restarting
    else:
        service_panels.hide_tile(navigation, instance_id)
    request.app.state.app_db.audit(user, "integration.panel", {"provider_id": stored["provider_id"], "enabled": body.enabled})
    return {"instance_id": instance_id, "enabled": body.enabled, "error": problem}


@router.get("/summary")
def get_summary(request: Request, user=Depends(require_role("operator"))):
    return manager(request).summary()


@router.get("/discover")
async def discover_containers(request: Request, user=Depends(require_role("operator"))):
    try:
        engine = getattr(request.app.state, "docker_engine", None)
        return await manager(request).discover_containers(engine)
    except IntegrationError as exc:
        translate_error(exc)


@router.get("/instances")
def list_instances(request: Request, user=Depends(require_role("operator"))):
    return {"items": manager(request).list_instances()}


@router.post("/instances")
def create_instance(body: InstanceCreate, request: Request, user=Depends(require_role("admin"))):
    try:
        return manager(request).create_instance(body.model_dump())
    except IntegrationError as exc:
        translate_error(exc)


@router.get("/instances/{instance_id}")
def get_instance(instance_id: str, request: Request, user=Depends(require_role("operator"))):
    value = manager(request).get_instance(instance_id)
    if not value:
        raise HTTPException(404, detail={"code": "instance_not_found", "message": "没有找到这个集成实例。"})
    return value


@router.put("/instances/{instance_id}")
def update_instance(instance_id: str, body: InstanceUpdate, request: Request, user=Depends(require_role("admin"))):
    try:
        return manager(request).update_instance(instance_id, body.model_dump(exclude_unset=True))
    except IntegrationError as exc:
        translate_error(exc)


@router.delete("/instances/{instance_id}")
def delete_instance(instance_id: str, request: Request, user=Depends(require_role("admin"))):
    try:
        result = manager(request).delete_instance(instance_id)
        service_panels.hide_tile(navigation_store(request), instance_id, remove=True)
        return result
    except IntegrationError as exc:
        translate_error(exc)


@router.post("/instances/{instance_id}/test")
async def test_instance(instance_id: str, request: Request, user=Depends(require_role("admin"))):
    try:
        return await manager(request).test_connection(instance_id)
    except IntegrationError as exc:
        translate_error(exc)


@router.post("/instances/{instance_id}/refresh")
async def refresh_instance(instance_id: str, request: Request, user=Depends(require_role("operator"))):
    try:
        return await manager(request).refresh(instance_id, reason="manual")
    except IntegrationError as exc:
        translate_error(exc)


@router.post("/instances/{instance_id}/visibility")
def set_visibility(instance_id: str, body: VisibilityInput, request: Request, user=Depends(require_role("operator"))):
    try:
        session_token = request.cookies.get("qnap_session", "")
        identity = session_token or str(user.get("user_id") or user.get("id") or user.get("username") or "unknown")
        viewer_key = hashlib.sha256((identity + ":" + body.client_id).encode("utf-8")).hexdigest()
        return manager(request).mark_visible(instance_id, viewer_key, body.visible, body.ttl_seconds)
    except IntegrationError as exc:
        translate_error(exc)


@router.get("/instances/{instance_id}/snapshot")
def get_snapshot(instance_id: str, request: Request, user=Depends(require_role("operator"))):
    value = manager(request).get_instance(instance_id)
    if not value:
        raise HTTPException(404, detail={"code": "instance_not_found", "message": "没有找到这个集成实例。"})
    return value.get("snapshot_state") or {"state": "unknown", "snapshot": {}}


@router.post("/instances/{instance_id}/actions/{action}")
async def perform_action(instance_id: str, action: str, body: ActionInput, request: Request,
                         user=Depends(require_role("operator"))):
    if action == "delete":
        # Deleting downloads (and maybe their files) is for administrators, and is recorded.
        if user.get("role") != "admin":
            raise HTTPException(403, detail={"code": "admin_required", "message": "只有管理员可以删除。"})
        request.app.state.app_db.audit(user, "integration.delete", {"instance_id": instance_id,
                                                                    "files": body.payload.get("delete_files") is True,
                                                                    "count": len(body.payload.get("hashes") or body.payload.get("ids") or [])})
    try:
        return await manager(request).perform_action(instance_id, action, body.payload)
    except IntegrationError as exc:
        translate_error(exc)
