from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from app.auth.dependencies import require_role
from app.services.compose_discovery import ComposeProjectDiscovery

router = APIRouter(prefix="/api/compose", tags=["compose-projects"])


def _discovery_service(request: Request) -> ComposeProjectDiscovery:
    service = getattr(request.app.state, "compose_discovery", None)
    if service is None:
        service = ComposeProjectDiscovery.from_environment()
        request.app.state.compose_discovery = service
    return service


@router.get("/projects")
def list_compose_projects(
    request: Request,
    refresh: bool = Query(default=False),
    user=Depends(require_role("operator")),
):
    """Discover Compose projects under the configured, read-only QNAP roots.

    Compose YAML and .env file contents are never read or returned in this task.
    """
    engine = getattr(request.app.state, "docker_engine", None)
    result = _discovery_service(request).discover(engine=engine, force=refresh)
    from app.services import protected_containers
    if protected_containers.is_admin(user):
        return result
    protected = frozenset(name.casefold() for name in protected_containers.names(request.app.state.app_db))
    if not protected:
        return result
    projects = []
    for project in result.get("projects", []):
        containers = [item for item in project.get("containers", []) if not protected_containers.item_protected(item, protected)]
        if project.get("containers") and not containers:
            continue
        removed = len(project.get("containers", [])) - len(containers)
        if removed:
            project = {**project, "containers": containers, "container_count": max(0, int(project.get("container_count", 0)) - removed),
                       "running_count": sum(1 for item in containers if item.get("state") == "running")}
        projects.append(project)
    return {**result, "projects": projects}

from app.api.compose_editor import router as compose_editor_router
router.include_router(compose_editor_router)

from app.api.compose_operations import router as compose_operations_router
from app.api.compose_projects import router as compose_projects_router
router.include_router(compose_operations_router)
router.include_router(compose_projects_router)

from app.api.compose_services import router as compose_services_router
router.include_router(compose_services_router)

from app.api.compose_log_stream import router as compose_log_stream_router
router.include_router(compose_log_stream_router)
