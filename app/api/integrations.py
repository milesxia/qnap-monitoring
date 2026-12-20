# T07.1 integration API
from __future__ import annotations

import hashlib

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.auth.dependencies import require_role
from app.services.integration_engine.http import IntegrationError

router = APIRouter(prefix="/api/integrations", tags=["integrations"])


def manager(request: Request):
    value = getattr(request.app.state, "integration_manager", None)
    if value is None:
        raise HTTPException(503, detail={"code": "integration_manager_unavailable", "message": "Integration manager is unavailable"})
    return value


def translate_error(exc: IntegrationError):
    raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": str(exc)})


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
        raise HTTPException(404, detail={"code": "instance_not_found", "message": "Integration instance was not found"})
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
        return manager(request).delete_instance(instance_id)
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
        raise HTTPException(404, detail={"code": "instance_not_found", "message": "Integration instance was not found"})
    return value.get("snapshot_state") or {"state": "unknown", "snapshot": {}}


@router.post("/instances/{instance_id}/actions/{action}")
async def perform_action(instance_id: str, action: str, body: ActionInput, request: Request,
                         user=Depends(require_role("operator"))):
    if action == "delete":
        # Deleting downloads (and maybe their files) is for administrators, and is recorded.
        if user.get("role") != "admin":
            raise HTTPException(403, detail={"code": "admin_required", "message": "Only administrators can delete"})
        request.app.state.app_db.audit(user, "integration.delete", {"instance_id": instance_id,
                                                                    "files": body.payload.get("delete_files") is True,
                                                                    "count": len(body.payload.get("hashes") or body.payload.get("ids") or [])})
    try:
        return await manager(request).perform_action(instance_id, action, body.payload)
    except IntegrationError as exc:
        translate_error(exc)
