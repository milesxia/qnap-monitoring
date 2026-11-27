from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.auth.dependencies import require_role
from app.services.compose_operations import ComposeOperationError
from app.services.compose_service_operations import ComposeServiceOperations

router = APIRouter(tags=["compose-services"])


class ComposeServiceOperationBody(BaseModel):
    file: str | None = Field(default=None, max_length=64)
    timeout: int = Field(default=120, ge=1, le=600)
    confirm: bool = False


def _service(request: Request) -> ComposeServiceOperations:
    service = getattr(request.app.state, "compose_service_operations", None)
    if service is None:
        raise HTTPException(
            status_code=503,
            detail={"code": "compose_service_operations_unavailable", "message": "Compose service operations are not initialized"},
        )
    return service


def _task_context(request: Request, project_id: str, service_name: str, operation: str, filename: str | None, user: dict):
    service = _service(request)
    tasks = getattr(request.app.state, "docker_tasks", None)
    if tasks is None:
        raise HTTPException(
            status_code=503,
            detail={"code": "docker_tasks_unavailable", "message": "Persistent Docker task queue is not initialized"},
        )
    try:
        service.validate_target(project_id, service_name, operation, filename)
    except ComposeOperationError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message, **exc.details},
        ) from exc
    requested_by = user.get("id") if isinstance(user, dict) else None
    if not isinstance(requested_by, int) or requested_by < 1:
        requested_by = None
    return tasks, requested_by


def _call(method, *args, **kwargs):
    try:
        return method(*args, **kwargs)
    except ComposeOperationError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message, **exc.details},
        ) from exc


@router.get("/projects/{project_id}/services")
def list_compose_services(
    project_id: str,
    request: Request,
    file: str | None = Query(default=None, max_length=64),
    user=Depends(require_role("operator")),
):
    return _call(_service(request).list_services, project_id, file)


@router.get("/projects/{project_id}/services/{service_name}/operations/preview")
def preview_compose_service_operation(
    project_id: str,
    service_name: str,
    request: Request,
    operation: str = Query(..., pattern="^(start|stop|restart)$"),
    file: str | None = Query(default=None, max_length=64),
    user=Depends(require_role("operator")),
):
    return _call(_service(request).preview, project_id, service_name, operation, file)


@router.post("/projects/{project_id}/services/{service_name}/start", status_code=202)
async def enqueue_compose_service_start(
    project_id: str,
    service_name: str,
    body: ComposeServiceOperationBody,
    request: Request,
    user=Depends(require_role("operator")),
):
    tasks, requested_by = _task_context(request, project_id, service_name, "start", body.file, user)
    task = await tasks.enqueue(
        "compose.service.start",
        {"project_id": project_id, "service": service_name, "file": body.file, "timeout": body.timeout},
        requested_by=requested_by,
    )
    return {"task": task}


@router.post("/projects/{project_id}/services/{service_name}/stop", status_code=202)
async def enqueue_compose_service_stop(
    project_id: str,
    service_name: str,
    body: ComposeServiceOperationBody,
    request: Request,
    user=Depends(require_role("operator")),
):
    if body.confirm is not True:
        raise HTTPException(
            status_code=400,
            detail={"code": "confirmation_required", "message": "Review the service operation preview and set confirm=true"},
        )
    tasks, requested_by = _task_context(request, project_id, service_name, "stop", body.file, user)
    task = await tasks.enqueue(
        "compose.service.stop",
        {"project_id": project_id, "service": service_name, "file": body.file, "timeout": body.timeout, "confirm": True},
        requested_by=requested_by,
    )
    return {"task": task}


@router.post("/projects/{project_id}/services/{service_name}/restart", status_code=202)
async def enqueue_compose_service_restart(
    project_id: str,
    service_name: str,
    body: ComposeServiceOperationBody,
    request: Request,
    user=Depends(require_role("operator")),
):
    if body.confirm is not True:
        raise HTTPException(
            status_code=400,
            detail={"code": "confirmation_required", "message": "Review the service operation preview and set confirm=true"},
        )
    tasks, requested_by = _task_context(request, project_id, service_name, "restart", body.file, user)
    task = await tasks.enqueue(
        "compose.service.restart",
        {"project_id": project_id, "service": service_name, "file": body.file, "timeout": body.timeout, "confirm": True},
        requested_by=requested_by,
    )
    return {"task": task}


@router.get("/projects/{project_id}/services/{service_name}/logs")
def get_compose_service_logs(
    project_id: str,
    service_name: str,
    request: Request,
    file: str | None = Query(default=None, max_length=64),
    tail: int = Query(default=200, ge=1, le=500),
    timestamps: bool = Query(default=True),
    user=Depends(require_role("operator")),
):
    return _call(
        _service(request).logs,
        project_id,
        service_name,
        file,
        tail=tail,
        timestamps=timestamps,
    )
