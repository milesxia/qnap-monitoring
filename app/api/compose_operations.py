from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.auth.dependencies import require_role
from app.services.compose_operations import ComposeOperationError, ComposeProjectOperations

router = APIRouter(tags=["compose-operations"])


class ComposeOperationBody(BaseModel):
    file: str | None = Field(default=None, max_length=64)
    timeout: int = Field(default=120, ge=1, le=600)
    # Pull newer images first (the card's "update" button).
    pull: bool = False


class ComposeDownBody(ComposeOperationBody):
    confirm: bool = False


def _operations(request: Request) -> ComposeProjectOperations:
    service = getattr(request.app.state, "compose_operations", None)
    if service is None:
        raise HTTPException(
            status_code=503,
            detail={"code": "compose_operations_unavailable", "message": "Compose operations service is not initialized"},
        )
    return service


def _task_context(request: Request, project_id: str, filename: str | None, user: dict):
    service = _operations(request)
    tasks = getattr(request.app.state, "docker_tasks", None)
    if tasks is None:
        raise HTTPException(
            status_code=503,
            detail={"code": "docker_tasks_unavailable", "message": "Persistent Docker task queue is not initialized"},
        )
    try:
        service.validate_target(project_id, filename)
    except ComposeOperationError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message, **exc.details},
        ) from exc
    requested_by = user.get("id") if isinstance(user, dict) else None
    if not isinstance(requested_by, int) or requested_by < 1:
        requested_by = None
    return tasks, requested_by


def _preview_call(operation: ComposeProjectOperations, project_id: str, action: str, filename: str | None):
    try:
        return operation.preview(project_id, action, filename)
    except ComposeOperationError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message, **exc.details},
        ) from exc


@router.get("/projects/{project_id}/operations/preview")
def preview_compose_operation(
    project_id: str,
    request: Request,
    operation: str = Query(..., pattern="^(up|down|restart)$"),
    file: str | None = Query(default=None, max_length=64),
    user=Depends(require_role("operator")),
):
    """Show the selected services and containers before a lifecycle action."""
    return _preview_call(_operations(request), project_id, operation, file)


@router.post("/projects/{project_id}/up", status_code=202)
async def enqueue_compose_up(
    project_id: str,
    body: ComposeOperationBody,
    request: Request,
    user=Depends(require_role("operator")),
):
    tasks, requested_by = _task_context(request, project_id, body.file, user)
    task = await tasks.enqueue(
        "compose.up",
        {"project_id": project_id, "file": body.file, "timeout": body.timeout, "pull": body.pull},
        requested_by=requested_by,
    )
    return {"task": task}


@router.post("/projects/{project_id}/restart", status_code=202)
async def enqueue_compose_restart(
    project_id: str,
    body: ComposeOperationBody,
    request: Request,
    user=Depends(require_role("operator")),
):
    tasks, requested_by = _task_context(request, project_id, body.file, user)
    task = await tasks.enqueue(
        "compose.restart",
        {"project_id": project_id, "file": body.file, "timeout": body.timeout},
        requested_by=requested_by,
    )
    return {"task": task}


@router.post("/projects/{project_id}/down", status_code=202)
async def enqueue_compose_down(
    project_id: str,
    body: ComposeDownBody,
    request: Request,
    user=Depends(require_role("admin")),
):
    if body.confirm is not True:
        raise HTTPException(
            status_code=400,
            detail={"code": "confirmation_required", "message": "Set confirm=true after reviewing the Compose Down preview"},
        )
    tasks, requested_by = _task_context(request, project_id, body.file, user)
    task = await tasks.enqueue(
        "compose.down",
        {"project_id": project_id, "file": body.file, "timeout": body.timeout, "confirm": True},
        requested_by=requested_by,
    )
    return {"task": task}
