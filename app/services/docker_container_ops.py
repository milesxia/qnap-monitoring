from __future__ import annotations

import asyncio
from typing import Any

from app.services.docker_engine import DockerEngineClient, DockerEngineError
from app.services.docker_tasks import DockerTaskManager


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
