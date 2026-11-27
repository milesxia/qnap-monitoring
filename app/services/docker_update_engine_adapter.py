from __future__ import annotations

import json
import re
import time
from urllib.parse import quote, urlencode
from typing import Any

from app.services.docker_engine import DockerEngineError


class DockerUpdateEngineAdapter:
    """Narrow internal adapter for transactional image replacement.

    The base DockerEngineClient keeps its approved public API surface. This adapter
    composes it and delegates ordinary reads/lifecycle calls while containing the
    additional update-only Docker API operations.
    """

    def __init__(self, engine: Any):
        if engine is None:
            raise ValueError("Docker Engine client is required")
        self._engine = engine

    _UPDATE_METHODS = {
        "inspect_container_for_recreate", "create_container_from_snapshot",
        "rename_container", "remove_container", "connect_container_network_config",
        "tag_image", "container_events",
    }

    def __getattribute__(self, name: str):
        if name in object.__getattribute__(self, "_UPDATE_METHODS"):
            engine = object.__getattribute__(self, "_engine")
            native = getattr(engine, name, None)
            if callable(native):
                return native
        return object.__getattribute__(self, name)

    def __getattr__(self, name: str):
        return getattr(self._engine, name)

    def inspect_container_for_recreate(self, container_id: str) -> dict[str, Any]:
        """Internal-only full snapshot for controlled update/rollback; callers must encrypt it at rest."""
        safe_id = self.validate_container_id(container_id)
        item = self._request(f"/containers/{safe_id}/json", max_bytes=2 * 1024 * 1024)
        if not isinstance(item, dict):
            raise DockerEngineError("invalid_daemon_response", "Docker Engine returned an invalid container snapshot")
        config = item.get("Config") if isinstance(item.get("Config"), dict) else {}
        host_config = json.loads(json.dumps(item.get("HostConfig") if isinstance(item.get("HostConfig"), dict) else {}))
        # Reuse the exact existing named/anonymous volumes. A new anonymous volume
        # must never be silently created during image replacement.
        mounts = item.get("Mounts") if isinstance(item.get("Mounts"), list) else []
        configured_mounts = host_config.get("Mounts") if isinstance(host_config.get("Mounts"), list) else []
        targets = {str(m.get("Target", "")) for m in configured_mounts if isinstance(m, dict)}
        binds = host_config.get("Binds") if isinstance(host_config.get("Binds"), list) else []
        for bind in binds:
            if isinstance(bind, str):
                parts = bind.split(":")
                if len(parts) >= 2:
                    targets.add(parts[1])
        for mount in mounts[:128]:
            if not isinstance(mount, dict):
                continue
            mount_type = str(mount.get("Type", "")).lower()
            target = str(mount.get("Destination", ""))
            source = str(mount.get("Name") if mount_type == "volume" else mount.get("Source", ""))
            if mount_type not in {"volume", "bind"} or not target or not source or target in targets:
                continue
            configured_mounts.append({"Type": mount_type, "Source": source, "Target": target, "ReadOnly": not bool(mount.get("RW", True))})
            targets.add(target)
        if configured_mounts:
            host_config["Mounts"] = configured_mounts
        network_settings = item.get("NetworkSettings") if isinstance(item.get("NetworkSettings"), dict) else {}
        networks = network_settings.get("Networks") if isinstance(network_settings.get("Networks"), dict) else {}
        endpoints: dict[str, Any] = {}
        for network_name, endpoint in list(networks.items())[:32]:
            if not isinstance(network_name, str) or not isinstance(endpoint, dict):
                continue
            endpoint_config = {}
            for key in ("Aliases", "Links", "IPAMConfig", "MacAddress", "DriverOpts", "GwPriority"):
                if key in endpoint:
                    endpoint_config[key] = endpoint[key]
            endpoints[network_name] = endpoint_config
        snapshot = {
            "id": str(item.get("Id", safe_id)),
            "name": str(item.get("Name", "")).lstrip("/"),
            "image_id": str(item.get("Image", "")),
            "config": json.loads(json.dumps(config)),
            "host_config": host_config,
            "networking_config": {"EndpointsConfig": endpoints} if endpoints else {},
            "state": json.loads(json.dumps(item.get("State") or {})),
        }
        if len(json.dumps(snapshot, separators=(",", ":")).encode("utf-8")) > 1024 * 1024:
            raise DockerEngineError("container_snapshot_too_large", "Container configuration snapshot exceeds the 1 MiB safety limit")
        return snapshot

    def create_container_from_snapshot(self, snapshot: dict[str, Any], image_reference: str, name: str, expected_image_id: str | None = None) -> dict[str, Any]:
        if not self.mutations_enabled:
            raise DockerEngineError("docker_mutations_disabled", "Container recreation is disabled")
        if not isinstance(snapshot, dict) or not isinstance(snapshot.get("config"), dict) or not isinstance(snapshot.get("host_config"), dict):
            raise DockerEngineError("invalid_container_snapshot", "Container recreation snapshot is invalid")
        safe_image_reference = self.validate_image_reference(image_reference)
        resolved_image = self.inspect_image(safe_image_reference)
        if expected_image_id and str(resolved_image.get("id", "")) != str(expected_image_id):
            raise DockerEngineError("image_reference_changed", "Image tag changed after preview; update was blocked")
        safe_name = str(name or "").strip().lstrip("/")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", safe_name):
            raise DockerEngineError("invalid_container_name", "Replacement container name is invalid")
        config = json.loads(json.dumps(snapshot["config"]))
        host_config = json.loads(json.dumps(snapshot["host_config"]))
        config["Image"] = safe_image_reference
        payload: dict[str, Any] = {**config, "HostConfig": host_config}
        networking = snapshot.get("networking_config")
        network_mode = str(host_config.get("NetworkMode", "") or "").lower()
        if isinstance(networking, dict) and networking.get("EndpointsConfig") and network_mode not in {"host", "none"} and not network_mode.startswith("container:"):
            payload["NetworkingConfig"] = networking
        query = urlencode({"name": safe_name})
        result = self._request(
            f"/containers/create?{query}", method="POST", accepted_statuses=(201,),
            json_body=payload, max_bytes=65536,
        )
        if not isinstance(result, dict) or not re.fullmatch(r"[a-fA-F0-9]{12,64}", str(result.get("Id", ""))):
            raise DockerEngineError("container_create_failed", "Docker Engine did not return a valid replacement container ID")
        return {"id": str(result["Id"]).lower(), "warnings": [str(item)[:240] for item in (result.get("Warnings") or [])[:20] if isinstance(item, str)]}

    def rename_container(self, container_id: str, name: str) -> dict[str, Any]:
        if not self.mutations_enabled:
            raise DockerEngineError("docker_mutations_disabled", "Container rename is disabled")
        safe_id = self.validate_container_id(container_id)
        safe_name = str(name or "").strip().lstrip("/")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", safe_name):
            raise DockerEngineError("invalid_container_name", "Container name is invalid")
        query = urlencode({"name": safe_name})
        self._request(f"/containers/{safe_id}/rename?{query}", method="POST", expect_json=False, accepted_statuses=(204,))
        return {"container_id": safe_id, "name": safe_name, "renamed": True}

    def remove_container(self, container_id: str) -> dict[str, Any]:
        """Remove only the container object. Volumes are explicitly never removed."""
        if not self.mutations_enabled:
            raise DockerEngineError("docker_mutations_disabled", "Container removal is disabled")
        safe_id = self.validate_container_id(container_id)
        query = urlencode({"force": "1", "v": "0"})
        self._request(f"/containers/{safe_id}?{query}", method="DELETE", expect_json=False, accepted_statuses=(204,))
        return {"container_id": safe_id, "removed": True, "volumes_removed": False}

    def connect_container_network_config(self, network: str, container_id: str, endpoint_config: dict[str, Any]) -> dict[str, Any]:
        if not self.mutations_enabled:
            raise DockerEngineError("docker_mutations_disabled", "Docker network operations are disabled")
        safe_id = self.validate_container_id(container_id)
        safe_network = self.validate_network_reference(network)
        if safe_network.lower() in {"bridge", "host", "none"}:
            raise DockerEngineError("reserved_network", "Built-in networks are not reconnected through this operation")
        if not isinstance(endpoint_config, dict):
            raise DockerEngineError("invalid_network_endpoint", "Network endpoint configuration is invalid")
        allowed = {"Aliases", "Links", "IPAMConfig", "MacAddress", "DriverOpts", "GwPriority"}
        clean = {key: endpoint_config[key] for key in allowed if key in endpoint_config}
        details = self.inspect_network(safe_network)
        network_id = str(details.get("id", ""))
        if not re.fullmatch(r"[a-fA-F0-9]{12,64}", network_id):
            raise DockerEngineError("network_usage_unknown", "Network identifier could not be verified")
        payload = {"Container": safe_id, "EndpointConfig": clean}
        self._request(f"/networks/{quote(network_id, safe='')}/connect", method="POST", accepted_statuses=(200, 201), expect_json=False, json_body=payload)
        return {"container_id": safe_id, "network": safe_network, "connected": True}

    def tag_image(self, source_reference: str, repository: str, tag: str | None = None) -> dict[str, Any]:
        if not self.enabled or not self.mutations_enabled:
            raise DockerEngineError("docker_mutations_disabled", "Docker image tagging is disabled")
        source = self.validate_image_reference(source_reference)
        target_repo = self.validate_image_reference(repository)
        target_tag = self.validate_image_tag(tag) or "latest"
        encoded = quote(source, safe="/:@._-")
        query = urlencode({"repo": target_repo, "tag": target_tag})
        self._request(f"/images/{encoded}/tag?{query}", method="POST", expect_json=False, accepted_statuses=(201,), max_bytes=65536)
        return {"source": source, "repository": target_repo, "tag": target_tag, "reference": f"{target_repo}:{target_tag}", "tagged": True}

    def container_events(self, since: int, until: int) -> list[dict[str, Any]]:
        """Read a bounded Docker event window; no unbounded event stream is kept open."""
        start = max(0, int(since))
        end = max(start, min(int(until), int(time.time())))
        filters = json.dumps({"event": ["stop", "start", "die", "oom", "health_status", "reload", "daemon_restart"], "type": ["container", "daemon"]}, separators=(",", ":"))
        query = urlencode({"since": str(start), "until": str(end), "filters": filters})
        body = self._request(
            f"/events?{query}", expect_json=False, raw_bytes=True,
            max_bytes=1024 * 1024, timeout_seconds=12,
        )
        if not isinstance(body, bytes):
            raise DockerEngineError("invalid_events_response", "Docker Engine returned an invalid event stream")
        events: list[dict[str, Any]] = []
        for line in body.splitlines()[:2000]:
            if not line.strip():
                continue
            try:
                item = json.loads(line.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                raise DockerEngineError("invalid_events_response", "Docker Engine returned malformed events")
            if isinstance(item, dict):
                events.append(item)
        return events
