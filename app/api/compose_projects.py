from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.auth.dependencies import require_role
from app.services.compose_editor import ComposeEditorError
from app.services.compose_generate import ComposeGenerateError
from app.services.compose_operations import ComposeOperationError
from app.services.docker_engine import DockerEngineError

router = APIRouter(tags=["compose-projects"])


class NewProjectBody(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    content: str = Field(min_length=1, max_length=512 * 1024)
    env: str = Field(default="", max_length=64 * 1024)
    root: str | None = Field(default=None, max_length=512)


class EnvBody(BaseModel):
    content: str = Field(default="", max_length=64 * 1024)
    expected_sha256: str = Field(default="", max_length=64)


class TakeoverBody(BaseModel):
    confirm: bool = False
    yaml: str | None = Field(default=None, max_length=512 * 1024)


def _manager(request: Request):
    manager = getattr(request.app.state, "compose_projects", None)
    if manager is None:
        raise HTTPException(status_code=503, detail={"code": "compose_projects_unavailable", "message": "Compose project service is not initialized"})
    return manager


def _call(function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except (ComposeEditorError, ComposeOperationError) as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message, **exc.details}) from exc
    except ComposeGenerateError as exc:
        raise HTTPException(status_code=422, detail={"code": exc.code, "message": exc.message}) from exc
    except DockerEngineError as exc:
        raise HTTPException(status_code=exc.http_status or 502, detail={"code": exc.code, "message": exc.public_message}) from exc


@router.get("/roots")
def compose_roots(request: Request, user=Depends(require_role("admin"))):
    """Folders new projects can be created in, and whether each is mounted writable."""
    return {"roots": _manager(request).writable_roots()}


@router.post("/projects", status_code=201)
def create_compose_project(body: NewProjectBody, request: Request, user=Depends(require_role("admin"))):
    result = _call(_manager(request).create_project, body.name, body.content, body.env, body.root)
    request.app.state.app_db.audit(user, "compose_project_create", {"project": body.name, "directory": result["directory"]})
    return result


@router.get("/projects/{project_id}/env")
def read_project_env(project_id: str, request: Request, user=Depends(require_role("admin"))):
    return _call(_manager(request).read_env, project_id)


@router.put("/projects/{project_id}/env")
def save_project_env(project_id: str, body: EnvBody, request: Request, user=Depends(require_role("admin"))):
    result = _call(_manager(request).save_env, project_id, body.content, body.expected_sha256)
    request.app.state.app_db.audit(user, "compose_env_save", {"project_id": project_id})
    return result


@router.get("/takeover/{container_id}")
def preview_takeover(container_id: str, request: Request, user=Depends(require_role("admin"))):
    """The Compose file that would recreate this container (contains its environment values)."""
    return _call(_manager(request).preview_takeover, container_id)


@router.post("/takeover/{container_id}", status_code=202)
async def enqueue_takeover(container_id: str, body: TakeoverBody, request: Request, user=Depends(require_role("admin"))):
    if body.confirm is not True:
        raise HTTPException(status_code=400, detail={"code": "confirmation_required", "message": "Review the generated file, then set confirm=true"})
    manager = _manager(request)
    _call(manager.preview_takeover, container_id)
    if body.yaml:
        _call(manager.stage_takeover_yaml, container_id, body.yaml)
    tasks = request.app.state.docker_tasks
    requested_by = user.get("id") if isinstance(user, dict) and isinstance(user.get("id"), int) else None
    task = await tasks.enqueue("compose.takeover", {"container_id": container_id, "confirm": True, "staged": bool(body.yaml)}, requested_by=requested_by)
    request.app.state.app_db.audit(user, "compose_takeover", {"container_id": container_id[:12], "task_id": task.get("id")})
    return {"task": task}
