from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.auth.dependencies import current_user, require_role
from app.services.docker_engine import DockerEngineError
import re

router = APIRouter(prefix="/api/docker", tags=["docker-management"])


@router.get("/status")
def docker_management_status(request: Request, user=Depends(current_user)):
    """Report the scaffold state without claiming Docker Engine is connected."""
    schema = request.app.state.docker_db.schema_status()
    engine = request.app.state.docker_engine.probe()
    return {
        "module": "docker-management",
        "phase": "engine-read-only",
        "database": schema,
        "engine": engine,
    }


@router.get("/nodes")
def list_docker_nodes(request: Request, user=Depends(current_user)):
    """List registered nodes; node registration is implemented in a later task."""
    return {"nodes": request.app.state.docker_db.list_nodes()}


@router.get("/tasks")
def list_docker_tasks(
    request: Request,
    limit: int = Query(default=50, ge=1, le=100),
    status: str | None = Query(default=None, pattern="^(queued|running|succeeded|failed|cancelled)$"),
    user=Depends(require_role("operator")),
):
    return {"tasks": request.app.state.docker_tasks.list_tasks(limit, status)}


@router.get("/tasks/{task_id}")
def get_docker_task(task_id: int, request: Request, user=Depends(require_role("operator"))):
    task = request.app.state.docker_tasks.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="task not found")
    return {"task": task}


@router.post("/tasks/{task_id}/cancel")
async def cancel_docker_task(task_id: int, request: Request, user=Depends(require_role("operator"))):
    task = await request.app.state.docker_tasks.cancel(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="task not found")
    if task["status"] != "cancelled":
        raise HTTPException(status_code=409, detail="only queued tasks can be cancelled")
    request.app.state.app_db.audit(user, "docker_task_cancel", {"task_id": task_id, "task_type": task["task_type"]})
    return {"task": task}


@router.get("/events")
async def docker_event_stream(request: Request, user=Depends(require_role("operator"))):
    bus = request.app.state.docker_tasks.events
    queue = await bus.subscribe()

    async def stream():
        try:
            yield "event: ready\ndata: {\"connected\":true}\n\n"
            while not await request.is_disconnected():
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                event_type = str(event.get("type", "message")).replace("\r", "").replace("\n", "")[:80]
                data = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
                yield f"event: {event_type}\ndata: {data}\n\n"
        finally:
            await bus.unsubscribe(queue)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


@router.get("/modules")
def list_docker_modules(request: Request, user=Depends(current_user)):
    """Expose bounded V11 service lifecycle status to authenticated users."""
    registry = getattr(request.app.state, "module_registry", None)
    if registry is None:
        return {"state": "not_initialized", "count": 0, "modules": []}
    return registry.snapshot()



def _guard_protected(request: Request, user, container_id: str) -> None:
    """Protected containers do not exist for anyone but administrators."""
    from app.services import protected_containers
    if protected_containers.hidden_for(user, container_id, request.app.state.app_db, getattr(request.app.state, "docker_engine", None)):
        raise HTTPException(status_code=404, detail={"code": "container_not_found", "message": "Container not found"})


def _docker_engine_call(request: Request, method_name: str, *args):
    engine = getattr(request.app.state, "docker_engine", None)
    if engine is None:
        raise HTTPException(status_code=503, detail={"code": "engine_not_initialized", "message": "Docker Engine service is not initialized"})
    try:
        return getattr(engine, method_name)(*args)
    except DockerEngineError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": exc.code, "message": exc.public_message},
        ) from exc


@router.get("/engine/status")
def docker_engine_status(request: Request, user=Depends(current_user)):
    """Probe the configured local Docker Engine Unix socket."""
    engine = getattr(request.app.state, "docker_engine", None)
    if engine is None:
        return {"configured": False, "connected": False, "state": "not_initialized", "read_only_client": True}
    return engine.probe()


@router.get("/engine/version")
def docker_engine_version(request: Request, user=Depends(current_user)):
    return _docker_engine_call(request, "version")


@router.get("/containers")
def list_engine_containers(
    request: Request,
    limit: int = Query(default=100, ge=1, le=200),
    user=Depends(current_user),
):
    from app.services import protected_containers
    return protected_containers.filter_listing(_docker_engine_call(request, "list_containers", limit), request.app.state.app_db, user)


@router.get("/images")
def list_engine_images(
    request: Request,
    limit: int = Query(default=100, ge=1, le=200),
    all_images: bool = Query(default=False),
    user=Depends(current_user),
):
    return _docker_engine_call(request, "list_images", limit, all_images)


@router.get("/images/detail")
def get_engine_image_detail(request: Request, reference: str = Query(min_length=1, max_length=255), user=Depends(current_user)):
    engine = getattr(request.app.state, "docker_engine", None)
    if engine is None:
        raise HTTPException(status_code=503, detail={"code": "engine_not_initialized", "message": "Docker Engine service is not initialized"})
    try:
        safe_reference = engine.validate_image_reference(reference)
    except DockerEngineError as exc:
        raise HTTPException(status_code=400, detail={"code": exc.code, "message": exc.public_message}) from exc
    return _docker_engine_call(request, "inspect_image", safe_reference)


async def _image_request_payload(request: Request) -> dict:
    try:
        declared = int(request.headers.get("content-length", "0") or 0)
    except ValueError:
        raise HTTPException(status_code=400, detail={"code": "invalid_content_length", "message": "Request size is invalid"})
    if declared > 8192:
        raise HTTPException(status_code=413, detail={"code": "request_too_large", "message": "Image request is too large"})
    body_buffer = bytearray()
    async for chunk in request.stream():
        body_buffer.extend(chunk)
        if len(body_buffer) > 8192:
            raise HTTPException(status_code=413, detail={"code": "request_too_large", "message": "Image request is too large"})
    body = bytes(body_buffer)
    try:
        value = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail={"code": "invalid_json", "message": "Request body must be valid JSON"})
    if not isinstance(value, dict):
        raise HTTPException(status_code=400, detail={"code": "invalid_request", "message": "Request body must be an object"})
    return value


def _enqueue_image_action(request: Request, reference: str, user: dict, task_type: str, tag: str | None = None):
    engine = getattr(request.app.state, "docker_engine", None)
    tasks = getattr(request.app.state, "docker_tasks", None)
    if engine is None or tasks is None:
        raise HTTPException(status_code=503, detail={"code": "docker_services_unavailable", "message": "Docker management services are not initialized"})
    if not engine.enabled:
        raise HTTPException(status_code=503, detail={"code": "docker_engine_disabled", "message": "Docker Engine integration is disabled"})
    if not engine.mutations_enabled:
        raise HTTPException(status_code=409, detail={"code": "docker_mutations_disabled", "message": "Docker image operations require QNAP_DOCKER_MUTATIONS_ENABLED=true"})
    try:
        safe_reference = engine.validate_image_reference(reference)
        safe_tag = engine.validate_image_tag(tag) if task_type == "image.pull" else None
        if safe_tag and "@sha256:" in safe_reference:
            raise DockerEngineError("invalid_image_tag", "A digest reference cannot be combined with a tag")
    except DockerEngineError as exc:
        raise HTTPException(status_code=400, detail={"code": exc.code, "message": exc.public_message}) from exc
    requested_by = user.get("id") if isinstance(user, dict) else None
    if not isinstance(requested_by, int) or requested_by < 1:
        requested_by = None
    payload = {"reference": safe_reference}
    if safe_tag:
        payload["tag"] = safe_tag
    return payload, requested_by, tasks


@router.post("/images/pull", status_code=202)
async def enqueue_image_pull(request: Request, user=Depends(require_role("operator"))):
    body = await _image_request_payload(request)
    payload, requested_by, tasks = _enqueue_image_action(request, body.get("reference", ""), user, "image.pull", body.get("tag"))
    task = await tasks.enqueue("image.pull", payload, requested_by=requested_by)
    return {"task": task}


@router.post("/images/remove", status_code=202)
async def enqueue_image_remove(request: Request, user=Depends(require_role("admin"))):
    body = await _image_request_payload(request)
    if body.get("confirm") is not True:
        raise HTTPException(status_code=400, detail={"code": "confirmation_required", "message": "Set confirm=true to request image removal"})
    payload, requested_by, tasks = _enqueue_image_action(request, body.get("reference", ""), user, "image.remove")
    task = await tasks.enqueue("image.remove", payload, requested_by=requested_by)
    return {"task": task}


@router.get("/networks")
def list_engine_networks(
    request: Request,
    limit: int = Query(default=100, ge=1, le=200),
    user=Depends(current_user),
):
    return _docker_engine_call(request, "list_networks", limit)


@router.get("/volumes")
def list_engine_volumes(
    request: Request,
    limit: int = Query(default=100, ge=1, le=200),
    user=Depends(current_user),
):
    return _docker_engine_call(request, "list_volumes", limit)


def _enqueue_container_action(request: Request, container_id: str, user: dict):
    engine = getattr(request.app.state, "docker_engine", None)
    tasks = getattr(request.app.state, "docker_tasks", None)
    if engine is None or tasks is None:
        raise HTTPException(status_code=503, detail={"code": "docker_services_unavailable", "message": "Docker management services are not initialized"})
    if not engine.enabled:
        raise HTTPException(status_code=503, detail={"code": "docker_engine_disabled", "message": "Docker Engine integration is disabled"})
    if not engine.mutations_enabled:
        raise HTTPException(status_code=409, detail={"code": "docker_mutations_disabled", "message": "Container actions require QNAP_DOCKER_MUTATIONS_ENABLED=true"})
    try:
        safe_id = engine.validate_container_id(container_id)
    except DockerEngineError as exc:
        raise HTTPException(status_code=400, detail={"code": exc.code, "message": exc.public_message}) from exc
    requested_by = user.get("id") if isinstance(user, dict) else None
    if not isinstance(requested_by, int) or requested_by < 1:
        requested_by = None
    return safe_id, requested_by, tasks


class ProtectedBody(BaseModel):
    names: list[str] = Field(default_factory=list, max_length=200)


@router.get("/protected")
def get_protected_containers(request: Request, user=Depends(require_role("admin"))):
    from app.services import protected_containers
    return {"names": protected_containers.names(request.app.state.app_db)}


@router.put("/protected")
def set_protected_containers(body: ProtectedBody, request: Request, user=Depends(require_role("admin"))):
    from app.services import protected_containers
    try:
        saved = protected_containers.save(request.app.state.app_db, body.names)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"code": str(exc), "message": "Too many protected containers"}) from exc
    request.app.state.app_db.audit(user, "docker_protected_containers", {"count": len(saved)})
    return {"names": saved}


@router.get("/containers/{container_id}")
def get_engine_container_detail(container_id: str, request: Request, user=Depends(current_user)):
    _guard_protected(request, user, container_id)
    return _docker_engine_call(request, "inspect_container", container_id)


@router.post("/containers/{container_id}/start", status_code=202)
async def enqueue_container_start(container_id: str, request: Request, user=Depends(require_role("operator"))):
    _guard_protected(request, user, container_id)
    safe_id, requested_by, tasks = _enqueue_container_action(request, container_id, user)
    task = await tasks.enqueue("container.start", {"container_id": safe_id}, requested_by=requested_by)
    return {"task": task}


@router.post("/containers/{container_id}/stop", status_code=202)
async def enqueue_container_stop(container_id: str, request: Request, user=Depends(require_role("operator"))):
    _guard_protected(request, user, container_id)
    safe_id, requested_by, tasks = _enqueue_container_action(request, container_id, user)
    task = await tasks.enqueue("container.stop", {"container_id": safe_id}, requested_by=requested_by)
    return {"task": task}


@router.post("/containers/{container_id}/restart", status_code=202)
async def enqueue_container_restart(container_id: str, request: Request, user=Depends(require_role("operator"))):
    _guard_protected(request, user, container_id)
    safe_id, requested_by, tasks = _enqueue_container_action(request, container_id, user)
    task = await tasks.enqueue("container.restart", {"container_id": safe_id}, requested_by=requested_by)
    return {"task": task}

@router.post("/containers/{container_id}/remove", status_code=202)
async def enqueue_container_remove(container_id: str, request: Request, user=Depends(require_role("operator"))):
    body = await request.json() if request.headers.get("content-length") not in (None, "0") else {}
    if not isinstance(body, dict) or body.get("confirm") is not True:
        raise HTTPException(status_code=400, detail={"code": "confirmation_required", "message": "Deleting a container needs confirm=true"})
    _guard_protected(request, user, container_id)
    safe_id, requested_by, tasks = _enqueue_container_action(request, container_id, user)
    task = await tasks.enqueue("container.remove", {"container_id": safe_id, "confirm": True}, requested_by=requested_by)
    request.app.state.app_db.audit(user, "docker_container_remove", {"container_id": safe_id[:12], "task_id": task.get("id")})
    return {"task": task}


@router.post("/images/prune", status_code=202)
async def enqueue_image_prune(request: Request, user=Depends(require_role("admin"))):
    engine = getattr(request.app.state, "docker_engine", None)
    tasks = getattr(request.app.state, "docker_tasks", None)
    if engine is None or tasks is None or not engine.enabled:
        raise HTTPException(status_code=503, detail={"code": "docker_engine_disabled", "message": "Docker Engine integration is disabled"})
    if not engine.mutations_enabled:
        raise HTTPException(status_code=409, detail={"code": "docker_mutations_disabled", "message": "Image actions require QNAP_DOCKER_MUTATIONS_ENABLED=true"})
    requested_by = user.get("id") if isinstance(user, dict) and isinstance(user.get("id"), int) else None
    task = await tasks.enqueue("image.prune", {}, requested_by=requested_by)
    request.app.state.app_db.audit(user, "docker_image_prune", {"task_id": task.get("id")})
    return {"task": task}


@router.get("/containers/{container_id}/stats")
def get_engine_container_stats(container_id: str, request: Request, user=Depends(current_user)):
    """Return one bounded Docker stats sample; unavailable metrics remain null."""
    _guard_protected(request, user, container_id)
    return _docker_engine_call(request, "container_stats", container_id)


@router.get("/containers/{container_id}/logs")
def get_engine_container_logs(
    container_id: str,
    request: Request,
    tail: int = Query(default=200, ge=1, le=500),
    timestamps: bool = Query(default=True),
    user=Depends(require_role("operator")),
):
    """Return a bounded log tail; logs are operator-only because they may contain secrets."""
    _guard_protected(request, user, container_id)
    return _docker_engine_call(request, "container_logs", container_id, tail, timestamps)

@router.get("/containers/{container_id}/attachments")
def get_container_attachments(container_id: str, request: Request, user=Depends(require_role("operator"))):
    """Inspect the container's live network and mount relationships."""
    _guard_protected(request, user, container_id)
    return _docker_engine_call(request, "container_attachments", container_id)


@router.get("/volumes/{name}/usage")
def get_volume_usage(name: str, request: Request, user=Depends(require_role("operator"))):
    engine = getattr(request.app.state, "docker_engine", None)
    if engine is None:
        raise HTTPException(status_code=503, detail={"code": "engine_not_initialized", "message": "Docker Engine service is not initialized"})
    try:
        safe_name = engine.validate_volume_name(name)
    except DockerEngineError as exc:
        raise HTTPException(status_code=400, detail={"code": exc.code, "message": exc.public_message}) from exc
    return _docker_engine_call(request, "volume_usage", safe_name)


def _enqueue_network_attachment(request: Request, user: dict, *, admin: bool = False):
    engine = getattr(request.app.state, "docker_engine", None)
    tasks = getattr(request.app.state, "docker_tasks", None)
    if engine is None or tasks is None:
        raise HTTPException(status_code=503, detail={"code": "docker_services_unavailable", "message": "Docker management services are not initialized"})
    if not engine.enabled:
        raise HTTPException(status_code=503, detail={"code": "docker_engine_disabled", "message": "Docker Engine integration is disabled"})
    if not engine.mutations_enabled:
        raise HTTPException(status_code=409, detail={"code": "docker_mutations_disabled", "message": "Docker network attachment operations require QNAP_DOCKER_MUTATIONS_ENABLED=true"})
    requested_by = user.get("id") if isinstance(user, dict) else None
    if not isinstance(requested_by, int) or requested_by < 1:
        requested_by = None
    return engine, tasks, requested_by


@router.post("/networks/connect", status_code=202)
async def enqueue_network_connect(request: Request, user=Depends(require_role("operator"))):
    body = await _image_request_payload(request)
    engine, tasks, requested_by = _enqueue_network_attachment(request, user)
    try:
        network = engine.validate_network_reference(body.get("network", ""))
        container_id = engine.validate_container_id(body.get("container_id", ""))
        aliases = body.get("aliases", [])
        if not isinstance(aliases, list) or len(aliases) > 16:
            raise DockerEngineError("invalid_network_alias", "Network aliases are invalid")
        for alias in aliases:
            if not isinstance(alias, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", alias):
                raise DockerEngineError("invalid_network_alias", "Network aliases are invalid")
    except DockerEngineError as exc:
        raise HTTPException(status_code=400, detail={"code": exc.code, "message": exc.public_message}) from exc
    task = await tasks.enqueue("network.connect", {"network": network, "container_id": container_id, "aliases": aliases}, requested_by=requested_by)
    return {"task": task}


@router.post("/networks/disconnect", status_code=202)
async def enqueue_network_disconnect(request: Request, user=Depends(require_role("admin"))):
    body = await _image_request_payload(request)
    if body.get("confirm") is not True:
        raise HTTPException(status_code=400, detail={"code": "confirmation_required", "message": "Set confirm=true to disconnect a container from a network"})
    engine, tasks, requested_by = _enqueue_network_attachment(request, user, admin=True)
    try:
        network = engine.validate_network_reference(body.get("network", ""))
        container_id = engine.validate_container_id(body.get("container_id", ""))
    except DockerEngineError as exc:
        raise HTTPException(status_code=400, detail={"code": exc.code, "message": exc.public_message}) from exc
    task = await tasks.enqueue("network.disconnect", {"network": network, "container_id": container_id}, requested_by=requested_by)
    return {"task": task}


@router.get("/networks/{reference}")
def get_engine_network_detail(reference: str, request: Request, user=Depends(current_user)):
    engine = getattr(request.app.state, "docker_engine", None)
    if engine is None:
        raise HTTPException(status_code=503, detail={"code": "engine_not_initialized", "message": "Docker Engine service is not initialized"})
    try:
        safe_reference = engine.validate_network_reference(reference)
    except DockerEngineError as exc:
        raise HTTPException(status_code=400, detail={"code": exc.code, "message": exc.public_message}) from exc
    return _docker_engine_call(request, "inspect_network", safe_reference)


@router.get("/volumes/{name}")
def get_engine_volume_detail(name: str, request: Request, user=Depends(current_user)):
    engine = getattr(request.app.state, "docker_engine", None)
    if engine is None:
        raise HTTPException(status_code=503, detail={"code": "engine_not_initialized", "message": "Docker Engine service is not initialized"})
    try:
        safe_name = engine.validate_volume_name(name)
    except DockerEngineError as exc:
        raise HTTPException(status_code=400, detail={"code": exc.code, "message": exc.public_message}) from exc
    return _docker_engine_call(request, "inspect_volume", safe_name)


def _enqueue_network_volume_action(request: Request, user: dict):
    engine = getattr(request.app.state, "docker_engine", None)
    tasks = getattr(request.app.state, "docker_tasks", None)
    if engine is None or tasks is None:
        raise HTTPException(status_code=503, detail={"code": "docker_services_unavailable", "message": "Docker management services are not initialized"})
    if not engine.enabled:
        raise HTTPException(status_code=503, detail={"code": "docker_engine_disabled", "message": "Docker Engine integration is disabled"})
    if not engine.mutations_enabled:
        raise HTTPException(status_code=409, detail={"code": "docker_mutations_disabled", "message": "Docker network and volume operations require QNAP_DOCKER_MUTATIONS_ENABLED=true"})
    requested_by = user.get("id") if isinstance(user, dict) else None
    if not isinstance(requested_by, int) or requested_by < 1:
        requested_by = None
    return tasks, requested_by


@router.post("/networks/create", status_code=202)
async def enqueue_network_create(request: Request, user=Depends(require_role("operator"))):
    body = await _image_request_payload(request)
    name = str(body.get("name", "")).strip()
    driver = str(body.get("driver", "bridge") or "bridge").lower()
    internal = body.get("internal", False)
    labels = body.get("labels", {})
    try:
        safe_name = request.app.state.docker_engine.validate_volume_name(name)
    except DockerEngineError as exc:
        raise HTTPException(status_code=400, detail={"code": exc.code, "message": exc.public_message}) from exc
    if driver != "bridge" or not isinstance(internal, bool) or not isinstance(labels, dict) or len(labels) > 32:
        raise HTTPException(status_code=400, detail={"code": "invalid_network_options", "message": "Only bridge networks with boolean internal and up to 32 labels are supported"})
    tasks, requested_by = _enqueue_network_volume_action(request, user)
    task = await tasks.enqueue("network.create", {"name": safe_name, "driver": "bridge", "internal": internal, "labels": request.app.state.docker_engine._safe_labels(labels)}, requested_by=requested_by)
    return {"task": task}


@router.post("/networks/remove", status_code=202)
async def enqueue_network_remove(request: Request, user=Depends(require_role("admin"))):
    body = await _image_request_payload(request)
    if body.get("confirm") is not True:
        raise HTTPException(status_code=400, detail={"code": "confirmation_required", "message": "Set confirm=true to request network removal"})
    reference = str(body.get("reference", "")).strip()
    try:
        safe_reference = request.app.state.docker_engine.validate_network_reference(reference)
    except DockerEngineError as exc:
        raise HTTPException(status_code=400, detail={"code": exc.code, "message": exc.public_message}) from exc
    tasks, requested_by = _enqueue_network_volume_action(request, user)
    task = await tasks.enqueue("network.remove", {"network": safe_reference}, requested_by=requested_by)
    return {"task": task}


@router.post("/volumes/create", status_code=202)
async def enqueue_volume_create(request: Request, user=Depends(require_role("operator"))):
    body = await _image_request_payload(request)
    try:
        safe_name = request.app.state.docker_engine.validate_volume_name(body.get("name", ""))
    except DockerEngineError as exc:
        raise HTTPException(status_code=400, detail={"code": exc.code, "message": exc.public_message}) from exc
    driver = str(body.get("driver", "local") or "local").lower()
    labels = body.get("labels", {})
    if driver != "local" or not isinstance(labels, dict) or len(labels) > 32:
        raise HTTPException(status_code=400, detail={"code": "invalid_volume_options", "message": "Only local volumes with up to 32 labels are supported"})
    tasks, requested_by = _enqueue_network_volume_action(request, user)
    task = await tasks.enqueue("volume.create", {"name": safe_name, "driver": "local", "labels": request.app.state.docker_engine._safe_labels(labels)}, requested_by=requested_by)
    return {"task": task}


@router.post("/volumes/remove", status_code=202)
async def enqueue_volume_remove(request: Request, user=Depends(require_role("admin"))):
    body = await _image_request_payload(request)
    if body.get("confirm") is not True:
        raise HTTPException(status_code=400, detail={"code": "confirmation_required", "message": "Set confirm=true to request volume removal"})
    try:
        safe_name = request.app.state.docker_engine.validate_volume_name(body.get("name", ""))
    except DockerEngineError as exc:
        raise HTTPException(status_code=400, detail={"code": exc.code, "message": exc.public_message}) from exc
    tasks, requested_by = _enqueue_network_volume_action(request, user)
    task = await tasks.enqueue("volume.remove", {"name": safe_name}, requested_by=requested_by)
    return {"task": task}
