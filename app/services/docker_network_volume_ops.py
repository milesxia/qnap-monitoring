from __future__ import annotations

import asyncio
from typing import Any

from app.services.docker_engine import DockerEngineClient, DockerEngineError
from app.services.docker_tasks import DockerTaskManager


class DockerNetworkVolumeOperations:
    """Register safe Docker network and local-volume task handlers."""

    def __init__(self, engine: DockerEngineClient):
        self.engine = engine

    def register(self, tasks: DockerTaskManager) -> None:
        tasks.register_handler("network.create", self._network_create)
        tasks.register_handler("network.remove", self._network_remove)
        tasks.register_handler("volume.create", self._volume_create)
        tasks.register_handler("volume.remove", self._volume_remove)
        tasks.register_handler("network.connect", self._network_connect)
        tasks.register_handler("network.disconnect", self._network_disconnect)

    def _require_mutations(self) -> None:
        if not self.engine.enabled:
            raise DockerEngineError("docker_engine_disabled", "Docker Engine integration is disabled")
        if not self.engine.mutations_enabled:
            raise DockerEngineError("docker_mutations_disabled", "Docker network and volume operations are disabled")

    async def _network_create(self, request: dict[str, Any], progress):
        self._require_mutations()
        name = self.engine.validate_volume_name(request.get("name", ""))
        driver = str(request.get("driver", "bridge") or "bridge").lower()
        if driver != "bridge":
            raise DockerEngineError("unsupported_network_driver", "Only bridge network creation is currently supported")
        internal = request.get("internal", False)
        labels = request.get("labels", {})
        if not isinstance(internal, bool) or not isinstance(labels, dict) or len(labels) > 32:
            raise DockerEngineError("invalid_network_options", "Network options are invalid")
        await progress({"phase": "creating", "percent": 20, "operation": "network.create"})
        result = await asyncio.to_thread(self.engine.create_network, name, internal, self.engine._safe_labels(labels))
        await progress({"phase": "completed", "percent": 100, "operation": "network.create"})
        return result

    async def _network_remove(self, request: dict[str, Any], progress):
        self._require_mutations()
        reference = self.engine.validate_network_reference(request.get("network", ""))
        await progress({"phase": "checking_usage", "percent": 15, "operation": "network.remove"})
        result = await asyncio.to_thread(self.engine.remove_network, reference)
        await progress({"phase": "completed", "percent": 100, "operation": "network.remove"})
        return result

    async def _volume_create(self, request: dict[str, Any], progress):
        self._require_mutations()
        name = self.engine.validate_volume_name(request.get("name", ""))
        driver = str(request.get("driver", "local") or "local").lower()
        labels = request.get("labels", {})
        if driver != "local" or not isinstance(labels, dict) or len(labels) > 32:
            raise DockerEngineError("invalid_volume_options", "Only local volumes with up to 32 labels are supported")
        await progress({"phase": "creating", "percent": 20, "operation": "volume.create"})
        result = await asyncio.to_thread(self.engine.create_volume, name, self.engine._safe_labels(labels), driver="local")
        await progress({"phase": "completed", "percent": 100, "operation": "volume.create"})
        return result

    async def _volume_remove(self, request: dict[str, Any], progress):
        self._require_mutations()
        name = self.engine.validate_volume_name(request.get("name", ""))
        await progress({"phase": "checking_usage", "percent": 10, "operation": "volume.remove"})
        result = await asyncio.to_thread(self.engine.remove_volume, name)
        await progress({"phase": "completed", "percent": 100, "operation": "volume.remove"})
        return result

    async def _network_connect(self, request: dict[str, Any], progress):
        self._require_mutations()
        network = self.engine.validate_network_reference(request.get("network", ""))
        container_id = self.engine.validate_container_id(request.get("container_id", ""))
        aliases = request.get("aliases", [])
        if not isinstance(aliases, list) or len(aliases) > 16:
            raise DockerEngineError("invalid_network_alias", "Network aliases are invalid")
        await progress({"phase": "connecting", "percent": 20, "operation": "network.connect"})
        result = await asyncio.to_thread(self.engine.connect_container_network, network, container_id, aliases)
        await progress({"phase": "completed", "percent": 100, "operation": "network.connect"})
        return result

    async def _network_disconnect(self, request: dict[str, Any], progress):
        self._require_mutations()
        network = self.engine.validate_network_reference(request.get("network", ""))
        container_id = self.engine.validate_container_id(request.get("container_id", ""))
        await progress({"phase": "disconnecting", "percent": 20, "operation": "network.disconnect"})
        result = await asyncio.to_thread(self.engine.disconnect_container_network, network, container_id)
        await progress({"phase": "completed", "percent": 100, "operation": "network.disconnect"})
        return result
