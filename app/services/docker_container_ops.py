from __future__ import annotations

import asyncio
import os
from typing import Any

from app.services.docker_engine import DockerEngineClient, DockerEngineError
from app.services.docker_tasks import DockerTaskManager


def is_management_container(container_id: str, name: str = "") -> bool:
    """The panel's own container: it must never stop or delete itself from its own UI."""
    management_name = os.environ.get("QNAP_MANAGEMENT_CONTAINER_NAME", "qnap-monitoring").strip().lstrip("/").casefold()
    host_id = os.environ.get("HOSTNAME", "").strip().lower()
    if management_name and name.lstrip("/").casefold() == management_name:
        return True
    return bool(host_id) and len(host_id) >= 8 and str(container_id).lower().startswith(host_id)


class DockerContainerOperations:
    """Register the small, explicit container lifecycle task allowlist."""

    ACTIONS = {
        "container.start": "start_container",
        "container.stop": "stop_container",
        "container.restart": "restart_container",
    }

    def __init__(self, engine: DockerEngineClient):
        self.engine = engine

    def register(self, tasks: DockerTaskManager) -> None:
        for task_type, method_name in self.ACTIONS.items():
            tasks.register_handler(task_type, self._make_handler(task_type, method_name))
        tasks.register_handler("container.remove", self._remove_handler)
        tasks.register_handler("image.prune", self._prune_handler)

    def _make_handler(self, task_type: str, method_name: str):
        async def handler(request: dict[str, Any], progress):
            container_id = self.engine.validate_container_id(request.get("container_id", ""))
            if not self.engine.mutations_enabled:
                raise DockerEngineError("docker_mutations_disabled", "Docker container actions are disabled")
            await progress({"phase": "connecting", "percent": 10, "action": task_type})
            result = await asyncio.to_thread(getattr(self.engine, method_name), container_id)
            await progress({"phase": "completed", "percent": 100, "action": task_type})
            return result

        return handler

    async def _remove_handler(self, request: dict[str, Any], progress):
        container_id = self.engine.validate_container_id(request.get("container_id", ""))
        if request.get("confirm") is not True:
            raise DockerEngineError("confirmation_required", "Deleting a container needs explicit confirmation")
        detail = await asyncio.to_thread(self.engine.inspect_container, container_id)
        if is_management_container(detail.get("id", container_id), detail.get("name", "")):
            raise DockerEngineError("management_container_protected", "The monitoring container cannot delete itself")
        await progress({"phase": "removing", "percent": 30, "action": "container.remove"})
        # A running container is stopped first; its volumes are always kept.
        result = await asyncio.to_thread(self.engine.remove_container, detail.get("id", container_id), True)
        await progress({"phase": "completed", "percent": 100, "action": "container.remove"})
        return {**result, "name": detail.get("name", "")}

    async def _prune_handler(self, request: dict[str, Any], progress):
        await progress({"phase": "pruning", "percent": 20, "action": "image.prune"})
        result = await asyncio.to_thread(self.engine.prune_images)
        await progress({"phase": "completed", "percent": 100, "action": "image.prune"})
        return result
