from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.auth.dependencies import require_role
from app.services.compose_discovery import ComposeProjectDiscovery
from app.services.compose_editor import ComposeEditorError, ComposeProjectEditor

router = APIRouter(tags=["compose-editor"])


class ComposeYamlValidateBody(BaseModel):
    file: str | None = Field(default=None, max_length=64)
    content: str | None = Field(default=None, max_length=1024 * 1024)


class ComposeYamlSaveBody(BaseModel):
    file: str | None = Field(default=None, max_length=64)
    content: str = Field(min_length=1, max_length=1024 * 1024)
    expected_sha256: str = Field(min_length=64, max_length=64)


def _discovery_service(request: Request) -> ComposeProjectDiscovery:
    service = getattr(request.app.state, "compose_discovery", None)
    if service is None:
        service = ComposeProjectDiscovery.from_environment()
        request.app.state.compose_discovery = service
    return service


def _editor_service(request: Request) -> ComposeProjectEditor:
    service = getattr(request.app.state, "compose_editor", None)
    if service is None:
        service = ComposeProjectEditor.from_environment()
        request.app.state.compose_editor = service
    return service


def _call(operation, *args, **kwargs):
    try:
        return operation(*args, **kwargs)
    except ComposeEditorError as exc:
        detail = {"code": exc.code, "message": exc.message, **exc.details}
        raise HTTPException(status_code=exc.status_code, detail=detail) from exc


@router.get("/projects/{project_id}/yaml")
def get_compose_yaml(
    request: Request,
    project_id: str,
    file: str | None = Query(default=None, max_length=64),
    user=Depends(require_role("admin")),
):
    """Read a Compose file. Admin-only because YAML may contain inline secrets."""
    engine = getattr(request.app.state, "docker_engine", None)
    return _call(_editor_service(request).read_yaml, project_id, _discovery_service(request), engine, file)


@router.post("/projects/{project_id}/validate")
def validate_compose_yaml(
    request: Request,
    project_id: str,
    body: ComposeYamlValidateBody,
    user=Depends(require_role("admin")),
):
    """Validate editor contents without writing to the project directory."""
    engine = getattr(request.app.state, "docker_engine", None)
    return _call(
        _editor_service(request).validate_yaml,
        project_id,
        _discovery_service(request),
        engine,
        body.file,
        body.content,
    )


@router.put("/projects/{project_id}/yaml")
def save_compose_yaml(
    request: Request,
    project_id: str,
    body: ComposeYamlSaveBody,
    user=Depends(require_role("admin")),
):
    """Save YAML only under explicitly allowlisted writable roots."""
    engine = getattr(request.app.state, "docker_engine", None)
    return _call(
        _editor_service(request).save_yaml,
        project_id,
        _discovery_service(request),
        engine,
        body.file,
        body.content,
        body.expected_sha256,
    )
