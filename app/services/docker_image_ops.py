from __future__ import annotations

import asyncio
from typing import Any

from app.services.docker_engine import DockerEngineClient, DockerEngineError
from app.services.docker_tasks import DockerTaskManager


class DockerImageOperations:
    """Register explicit image pull and safe, non-forced image removal tasks."""

    def __init__(self, engine: DockerEngineClient, mirror_catalog: Any = None):
        self.engine = engine
        # Set when the panel has a mirror catalog: plain pulls then follow the
        # mirror mode chosen under 代理与镜像源.
        self.mirror_catalog = mirror_catalog

    def register(self, tasks: DockerTaskManager) -> None:
        tasks.register_handler("image.pull", self._pull_handler)
        tasks.register_handler("image.remove", self._remove_handler)

    def _require_mutations(self) -> None:
        if not self.engine.enabled:
            raise DockerEngineError("docker_engine_disabled", "Docker Engine integration is disabled")
        if not self.engine.mutations_enabled:
            raise DockerEngineError("docker_mutations_disabled", "Docker image operations are disabled")

    async def _pull_handler(self, request: dict[str, Any], progress):
        self._require_mutations()
        reference = self.engine.validate_image_reference(request.get("reference", ""))
        tag = self.engine.validate_image_tag(request.get("tag"))
        await progress({"phase": "connecting", "percent": 5, "operation": "image.pull"})
        loop = asyncio.get_running_loop()

        def publish_from_worker(data: dict[str, Any]) -> None:
            future = asyncio.run_coroutine_threadsafe(progress(data), loop)
            try:
                future.result(timeout=5.0)
            except Exception:
                # Progress delivery must never abort a valid Docker image pull.
                pass

        if self.mirror_catalog is not None:
            from app.services.registry_mirrors import pull_with_policy
            full = f"{reference}:{tag}" if tag else reference
            pulled = await asyncio.to_thread(pull_with_policy, self.engine, self.mirror_catalog, full, None, publish_from_worker)
            result = {**(pulled.get("pull") or {}), "mirror": pulled.get("mirror"), "fallback": bool(pulled.get("fallback"))}
        else:
            result = await asyncio.to_thread(self.engine.pull_image, reference, tag, publish_from_worker)
        await progress({"phase": "completed", "percent": 100, "operation": "image.pull"})
        return result

    async def _remove_handler(self, request: dict[str, Any], progress):
        self._require_mutations()
        reference = self.engine.validate_image_reference(request.get("reference", ""))
        await progress({"phase": "checking_usage", "percent": 10, "operation": "image.remove"})
        result = await asyncio.to_thread(self.engine.remove_image, reference)
        await progress({"phase": "completed", "percent": 100, "operation": "image.remove"})
        return result
