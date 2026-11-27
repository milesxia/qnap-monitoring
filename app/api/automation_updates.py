from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, ConfigDict

from app.auth.dependencies import require_role
from app.services.automation_update_manager import AutomationUpdateError, AutomationUpdateManager
from app.services.automation_update_store import AutomationUpdateStoreError


router = APIRouter(prefix="/api/automation", tags=["automation-updates"])


class UpdatePolicyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    auto_update_enabled: bool = False
    check_interval_seconds: int = Field(default=21600, ge=900, le=604800)
    cleanup_old_image: bool = False
    recovery_enabled: bool = False
    recover_on_unhealthy: bool = True
    recover_on_abnormal_exit: bool = True
    recover_on_normal_exit: bool = False
    recover_on_daemon_restart: bool = False
    cpu_threshold_percent: float | None = Field(default=None, ge=1, le=100)
    memory_threshold_percent: float | None = Field(default=None, ge=1, le=100)
    mirror_id: str | None = Field(default=None, max_length=80)
    threshold_consecutive_samples: int = Field(default=3, ge=2, le=20)
    recovery_cooldown_seconds: int = Field(default=300, ge=60, le=86400)
    max_recovery_attempts: int = Field(default=3, ge=1, le=10)


class ApplyUpdateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: bool = False


class UpdatePreviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mirror_id: str | None = Field(default=None, max_length=80)


class BatchApplyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: bool = False
    plan_ids: list[str] = Field(min_length=1, max_length=100)


class RegistryMirrorBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=64)
    url: str = Field(min_length=8, max_length=255)


class PullWithMirrorBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    image_reference: str = Field(min_length=1, max_length=512)
    mirror_id: str | None = Field(default=None, max_length=80)


def _manager(request: Request) -> AutomationUpdateManager:
    service = getattr(request.app.state, "automation_update_manager", None)
    if service is None:
        raise HTTPException(status_code=503, detail={"code": "automation_update_manager_unavailable", "message": "Automation update manager is not initialized"})
    return service


def _call(method, *args, **kwargs):
    try:
        return method(*args, **kwargs)
    except (AutomationUpdateError, AutomationUpdateStoreError) as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc


def _requested_by(user: dict[str, Any]) -> int | None:
    value = user.get("id") if isinstance(user, dict) else None
    return value if isinstance(value, int) and value > 0 else None


def _audit(request: Request, user: dict[str, Any], action: str, detail: dict[str, Any]) -> None:
    app_db = getattr(request.app.state, "app_db", None)
    if app_db is not None and hasattr(app_db, "audit"):
        try:
            app_db.audit(user, action, detail)
        except Exception:
            pass


@router.get("/update-policies")
def list_update_policies(request: Request, user=Depends(require_role("operator"))):
    items = _manager(request).store.list_policies()
    return {"items": items, "count": len(items)}


@router.put("/update-policies/{container_id}")
def put_update_policy(container_id: str, body: UpdatePolicyBody, request: Request, user=Depends(require_role("admin"))):
    service = _manager(request)
    result = _call(service.save_policy, container_id, body.model_dump())
    _audit(request, user, "automation.update_policy.save", {
        "container_id": container_id[:64],
        "auto_update_enabled": body.auto_update_enabled,
        "recovery_enabled": body.recovery_enabled,
    })
    return {"policy": result}


@router.delete("/update-policies/{container_id}")
def delete_update_policy(container_id: str, request: Request, user=Depends(require_role("admin"))):
    service = _manager(request)
    safe_id = _call(service._id, container_id)
    removed = service.store.delete_policy(safe_id)
    _audit(request, user, "automation.update_policy.delete", {"container_id": container_id[:64], "removed": removed})
    return {"removed": removed}


@router.post("/containers/{container_id}/update-preview")
def preview_container_update(container_id: str, request: Request, body: UpdatePreviewBody = UpdatePreviewBody(), user=Depends(require_role("admin"))):
    result = _call(_manager(request).preview_update, container_id, mirror_id=body.mirror_id)
    _audit(request, user, "automation.container_update.preview", {
        "container_id": container_id[:64],
        "update_available": bool(result.get("update_available")),
        "plan_id": result.get("plan_id"),
    })
    return result


@router.post("/update-plans/{plan_id}/apply", status_code=202)
async def apply_container_update(plan_id: str, body: ApplyUpdateBody, request: Request, user=Depends(require_role("admin"))):
    if body.confirm is not True:
        raise HTTPException(status_code=400, detail={"code": "confirmation_required", "message": "Review the update preview and set confirm=true"})
    service = _manager(request)
    try:
        task = await service.enqueue_update(plan_id, requested_by=_requested_by(user))
    except (AutomationUpdateError, AutomationUpdateStoreError) as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc
    _audit(request, user, "automation.container_update.enqueue", {"plan_id": plan_id, "task_id": task.get("task_id") if isinstance(task, dict) else None})
    return {"task": task}


@router.post("/update-plans/batch-apply", status_code=202)
async def batch_apply_updates(body: BatchApplyBody, request: Request, user=Depends(require_role("admin"))):
    if body.confirm is not True:
        raise HTTPException(status_code=400, detail={"code": "confirmation_required", "message": "请确认批量更新目标后再提交"})
    result = _call(_manager(request).enqueue_updates, body.plan_ids, requested_by=_requested_by(user))
    _audit(request, user, "automation.container_update.batch_enqueue", {"plan_count": len(body.plan_ids), "queued_count": result.get("queued_count"), "failed_count": result.get("failed_count")})
    return result


@router.get("/registry-mirrors")
def list_registry_mirrors(request: Request, user=Depends(require_role("operator"))):
    return {"items": _manager(request).mirror_catalog.list(), "scope": "Docker Hub only", "note": "公共第三方镜像可用性随时间和网络变化，使用前建议探测"}


@router.post("/registry-mirrors/custom", status_code=201)
def add_registry_mirror(body: RegistryMirrorBody, request: Request, user=Depends(require_role("admin"))):
    service = _manager(request)
    try:
        result = service.mirror_catalog.add(body.name, body.url)
    except Exception as exc:
        raise HTTPException(status_code=getattr(exc, "status_code", 400), detail={"code": getattr(exc, "code", "mirror_add_failed"), "message": getattr(exc, "message", "无法添加镜像地址")}) from exc
    _audit(request, user, "automation.registry_mirror.add", {"mirror_id": result.get("id"), "url": result.get("url")})
    return {"mirror": result}


@router.delete("/registry-mirrors/custom/{mirror_id}")
def delete_registry_mirror(mirror_id: str, request: Request, user=Depends(require_role("admin"))):
    service = _manager(request)
    try:
        removed = service.mirror_catalog.delete(mirror_id)
    except Exception as exc:
        raise HTTPException(status_code=getattr(exc, "status_code", 400), detail={"code": getattr(exc, "code", "mirror_delete_failed"), "message": getattr(exc, "message", "无法删除镜像地址")}) from exc
    _audit(request, user, "automation.registry_mirror.delete", {"mirror_id": mirror_id, "removed": removed})
    return {"removed": removed}


@router.post("/registry-mirrors/{mirror_id}/probe")
def probe_registry_mirror(mirror_id: str, request: Request, user=Depends(require_role("operator"))):
    try:
        return _manager(request).mirror_catalog.probe(mirror_id)
    except Exception as exc:
        raise HTTPException(status_code=getattr(exc, "status_code", 400), detail={"code": getattr(exc, "code", "mirror_probe_failed"), "message": getattr(exc, "message", "镜像探测失败")}) from exc


@router.post("/images/pull-with-mirror", status_code=202)
async def pull_image_with_mirror(body: PullWithMirrorBody, request: Request, user=Depends(require_role("admin"))):
    service = _manager(request)
    try:
        task = await service.enqueue_pull_image_with_mirror(body.image_reference, body.mirror_id, requested_by=_requested_by(user))
    except (AutomationUpdateError, AutomationUpdateStoreError) as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc
    _audit(request, user, "automation.image.pull_with_mirror", {"image_reference": body.image_reference[:256], "mirror_id": body.mirror_id, "task_id": task.get("task_id") if isinstance(task, dict) else None})
    return {"task": task}


@router.get("/update-runs")
def list_update_runs(request: Request, limit: int = 50, user=Depends(require_role("operator"))):
    items = _manager(request).store.list_runs(limit)
    return {"items": items, "count": len(items)}


@router.post("/update-policies/{container_id}/reset-circuit")
def reset_update_circuit(container_id: str, request: Request, user=Depends(require_role("admin"))):
    result = _call(_manager(request).reset_circuit, container_id)
    _audit(request, user, "automation.update_policy.reset_circuit", {"container_id": container_id[:64]})
    return {"policy": result}


@router.get("/update-manager/health")
def update_manager_health(request: Request, user=Depends(require_role("operator"))):
    return _manager(request).healthcheck()
