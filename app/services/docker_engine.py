from __future__ import annotations

import http.client
import json
import os
import re
import socket
import stat
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

DEFAULT_SOCKET_PATH = "/var/run/docker.sock"
MIN_API_VERSION = (1, 24)
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_LOG_RESPONSE_BYTES = 1024 * 1024
MAX_PULL_RESPONSE_BYTES = 8 * 1024 * 1024
DEFAULT_TIMEOUT_SECONDS = 3.0
MAX_LIST_LIMIT = 200
_SENSITIVE_LABEL_PARTS = ("password", "passwd", "token", "secret", "credential", "authorization", "api_key")
_API_VERSION_RE = re.compile(r"^1\.(\d{1,3})$")
_CONTAINER_ID_RE = re.compile(r"^[a-fA-F0-9]{12,64}$")
_IMAGE_ID_RE = re.compile(r"^(?:sha256:)?[a-fA-F0-9]{64}$")
_IMAGE_REFERENCE_RE = re.compile(r"^(?=.{1,255}$)(?:[A-Za-z0-9.-]+(?::[0-9]{1,5})?/)?[a-z0-9]+(?:[._-][a-z0-9]+)*(?:/[a-z0-9]+(?:[._-][a-z0-9]+)*)*(?::[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?(?:@sha256:[a-fA-F0-9]{64})?$")
_IMAGE_TAG_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$")


class DockerEngineError(RuntimeError):
    """Safe, user-displayable Docker Engine connection or response error."""

    def __init__(self, code: str, public_message: str, http_status: int | None = None):
        super().__init__(public_message)
        self.code = code
        self.public_message = public_message
        self.http_status = http_status


class _UnixHTTPConnection(http.client.HTTPConnection):
    """HTTPConnection transport over a Unix domain socket only."""

    def __init__(self, socket_path: str, timeout: float):
        super().__init__(host="localhost", timeout=timeout)
        self._socket_path = socket_path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        try:
            sock.connect(self._socket_path)
        except Exception:
            sock.close()
            raise
        self.sock = sock


class DockerEngineClient:
    """Docker Engine API client over a local Unix socket.

    Read APIs require QNAP_DOCKER_ENABLED. Explicit container lifecycle and image
    pull/removal operations additionally require QNAP_DOCKER_MUTATIONS_ENABLED.
    Image removal is non-forced and refuses images still referenced by containers.
    No TCP endpoints, arbitrary URLs, container removal, exec, or host commands
    are exposed.
    """

    def __init__(
        self,
        socket_path: str | Path = DEFAULT_SOCKET_PATH,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        *,
        enabled: bool = True,
        mutations_enabled: bool = False,
    ):
        raw_path = str(socket_path)
        if not raw_path.startswith("/") or raw_path.startswith("//"):
            raise ValueError("Docker Engine socket path must be an absolute local path")
        if "\x00" in raw_path:
            raise ValueError("Docker Engine socket path is invalid")
        self.socket_path = raw_path
        self.timeout = max(0.5, min(float(timeout), 10.0))
        self.enabled = bool(enabled)
        # Mutations require a second explicit opt-in in addition to socket access.
        self.mutations_enabled = bool(enabled and mutations_enabled)
        self._configuration_error = False
        self._lock = threading.RLock()
        self._api_version: str | None = None
        self._version_info: dict[str, Any] | None = None
        self._version_checked_at = 0.0

    @staticmethod
    def _parse_enabled(value: str | None) -> tuple[bool, bool]:
        """Return (enabled, valid); unknown values fail closed."""
        if value is None:
            return False, True
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return True, True
        if normalized in {"0", "false", "no", "off", ""}:
            return False, True
        return False, False

    @classmethod
    def from_environment(cls) -> "DockerEngineClient":
        enabled, enabled_valid = cls._parse_enabled(os.environ.get("QNAP_DOCKER_ENABLED"))
        mutations, mutations_valid = cls._parse_enabled(os.environ.get("QNAP_DOCKER_MUTATIONS_ENABLED"))
        raw_path = os.environ.get("QNAP_DOCKER_SOCKET_PATH", DEFAULT_SOCKET_PATH)
        try:
            timeout = float(os.environ.get("QNAP_DOCKER_HTTP_TIMEOUT", str(DEFAULT_TIMEOUT_SECONDS)))
        except (TypeError, ValueError):
            timeout = DEFAULT_TIMEOUT_SECONDS
        try:
            client = cls(raw_path, timeout, enabled=enabled, mutations_enabled=mutations)
        except ValueError:
            client = cls(DEFAULT_SOCKET_PATH, timeout, enabled=enabled, mutations_enabled=False)
            client._configuration_error = True
        if not enabled_valid or not mutations_valid:
            client._configuration_error = True
            client.enabled = False if not enabled_valid else client.enabled
            client.mutations_enabled = False
        if not client.enabled:
            client.mutations_enabled = False
        return client

    def configuration_status(self) -> dict[str, Any]:
        """Non-networking health data suitable for the module registry."""
        if not self.enabled:
            return {
                "enabled": False,
                "configured": not self._configuration_error,
                "socket_path_configured": not self._configuration_error,
                "socket_available": False,
                "connected": False,
                "state": "disabled" if not self._configuration_error else "invalid_configuration",
                "transport": "unix_socket",
                "read_only_client": True,
                "mutations_enabled": False,
            }
        try:
            path = Path(self.socket_path)
            available = path.is_socket() and not self._configuration_error
        except OSError:
            available = False
        return {
            "enabled": True,
            "configured": not self._configuration_error,
            "socket_path_configured": not self._configuration_error,
            "socket_available": available,
            "connected": False,
            "state": "invalid_configuration" if self._configuration_error else ("ready" if available else "disconnected"),
            "transport": "unix_socket",
            "read_only_client": not self.mutations_enabled,
            "mutations_enabled": self.mutations_enabled,
        }

    def start(self) -> dict[str, Any]:
        # Docker access is opt-in and never blocks NAS monitoring startup.
        return self.configuration_status()

    def stop(self) -> None:
        with self._lock:
            self._api_version = None
            self._version_info = None
            self._version_checked_at = 0.0

    def _socket_ready(self) -> None:
        if not self.enabled:
            raise DockerEngineError("docker_engine_disabled", "Docker Engine integration is disabled")
        if self._configuration_error:
            raise DockerEngineError("invalid_configuration", "Docker Engine socket configuration is invalid")
        path = Path(self.socket_path)
        try:
            mode = path.stat().st_mode
        except FileNotFoundError as exc:
            raise DockerEngineError("socket_not_found", "Docker Engine socket is not mounted") from exc
        except PermissionError as exc:
            raise DockerEngineError("socket_permission_denied", "Docker Engine socket cannot be accessed") from exc
        except OSError as exc:
            raise DockerEngineError("socket_unavailable", "Docker Engine socket is unavailable") from exc
        if not stat.S_ISSOCK(mode):
            raise DockerEngineError("socket_invalid", "Configured Docker Engine path is not a Unix socket")

    def _request(
        self,
        path: str,
        *,
        versioned: bool = True,
        expect_json: bool = True,
        method: str = "GET",
        accepted_statuses: tuple[int, ...] = (200,),
        raw_bytes: bool = False,
        max_bytes: int = MAX_RESPONSE_BYTES,
        timeout_seconds: float | None = None,
        on_chunk=None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        route_path = path.split("?", 1)[0]
        if not path.startswith("/") or ".." in route_path.split("/"):
            raise DockerEngineError("invalid_api_path", "Invalid Docker API path")
        if method not in {"GET", "POST", "DELETE"}:
            raise DockerEngineError("invalid_api_method", "Docker API method is not allowed")
        if method in {"POST", "DELETE"}:
            if not self.mutations_enabled:
                raise DockerEngineError("docker_mutations_disabled", "Docker mutations are disabled")
            allowed_post = bool(
                re.fullmatch(r"/containers/[a-fA-F0-9]{12,64}/(?:start|stop|restart)", route_path)
                or route_path == "/containers/create"
                or bool(re.fullmatch(r"/containers/[a-fA-F0-9]{12,64}/rename", route_path))
                or route_path == "/images/create"
                or bool(re.fullmatch(r"/images/[A-Za-z0-9_./:@-]{1,300}/tag", route_path))
                or route_path == "/networks/create"
                or route_path == "/volumes/create"
                or bool(re.fullmatch(r"/networks/[a-fA-F0-9]{12,64}/(?:connect|disconnect)", route_path))
            )
            allowed_delete = bool(
                re.fullmatch(r"/images/[A-Za-z0-9_./:@-]{1,300}", route_path)
                or re.fullmatch(r"/networks/[A-Za-z0-9_.-]{1,128}", route_path)
                or re.fullmatch(r"/volumes/[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", route_path)
                or bool(re.fullmatch(r"/containers/[a-fA-F0-9]{12,64}", route_path))
            )
            if (method == "POST" and not allowed_post) or (method == "DELETE" and not allowed_delete):
                raise DockerEngineError("invalid_api_path", "Docker mutation endpoint is not allowed")
        self._socket_ready()
        request_path = path
        if versioned:
            api_version = self._ensure_api_version()
            request_path = f"/v{api_version}{path}"
        request_timeout = self.timeout if timeout_seconds is None else max(0.5, min(float(timeout_seconds), 180.0))
        connection = _UnixHTTPConnection(self.socket_path, request_timeout)
        try:
            headers = {"Accept": "application/json", "Connection": "close"}
            body = None
            if json_body is not None:
                body = json.dumps(json_body, separators=(",", ":")).encode("utf-8")
                max_request_bytes = 262144 if route_path == "/containers/create" else 16384
                if len(body) > max_request_bytes:
                    raise DockerEngineError("request_too_large", "Docker Engine request exceeded the safety limit")
                headers["Content-Type"] = "application/json"
                headers["Content-Length"] = str(len(body))
            if body is None:
                connection.request(method, request_path, headers=headers)
            else:
                connection.request(method, request_path, body=body, headers=headers)
            response = connection.getresponse()
            if on_chunk is None:
                body = response.read(max_bytes + 1)
                if len(body) > max_bytes:
                    raise DockerEngineError("response_too_large", "Docker Engine response exceeded the safety limit")
            else:
                chunks = []
                total = 0
                while True:
                    reader = getattr(response, "read1", response.read)
                    chunk = reader(65536)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise DockerEngineError("response_too_large", "Docker Engine response exceeded the safety limit")
                    chunks.append(chunk)
                    on_chunk(chunk)
                body = b"".join(chunks)
            if response.status not in accepted_statuses:
                if response.status in (401, 403):
                    raise DockerEngineError("daemon_access_denied", "Docker Engine denied access to the socket", response.status)
                if response.status == 404:
                    raise DockerEngineError("api_endpoint_not_found", "Docker Engine API endpoint is not available", response.status)
                raise DockerEngineError("daemon_http_error", "Docker Engine returned an unsuccessful response", response.status)
            if response.status == 304:
                return {"http_status": 304, "changed": False}
            if not expect_json:
                return body if raw_bytes else body.decode("utf-8", errors="replace")
            try:
                return json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise DockerEngineError("invalid_daemon_response", "Docker Engine returned invalid JSON") from exc
        except DockerEngineError:
            raise
        except (socket.timeout, TimeoutError) as exc:
            raise DockerEngineError("daemon_timeout", "Docker Engine did not respond before the timeout") from exc
        except (FileNotFoundError, ConnectionRefusedError, BrokenPipeError) as exc:
            raise DockerEngineError("daemon_unavailable", "Docker Engine is not accepting socket connections") from exc
        except PermissionError as exc:
            raise DockerEngineError("socket_permission_denied", "Docker Engine socket access was denied") from exc
        except OSError as exc:
            raise DockerEngineError("socket_unavailable", "Docker Engine socket is unavailable") from exc
        except http.client.HTTPException as exc:
            raise DockerEngineError("invalid_daemon_response", "Docker Engine returned an invalid HTTP response") from exc
        finally:
            connection.close()

    def _ensure_api_version(self) -> str:
        with self._lock:
            if self._api_version and (time.monotonic() - self._version_checked_at) < 300:
                return self._api_version
            info = self._request("/version", versioned=False, expect_json=True)
            if not isinstance(info, dict):
                raise DockerEngineError("invalid_daemon_response", "Docker Engine version response is invalid")
            raw_version = info.get("ApiVersion")
            match = _API_VERSION_RE.fullmatch(str(raw_version or ""))
            if not match or int(match.group(1)) < MIN_API_VERSION[1]:
                raise DockerEngineError("unsupported_api_version", "Docker Engine API version is unsupported")
            self._api_version = str(raw_version)
            self._version_info = self._safe_version(info)
            self._version_checked_at = time.monotonic()
            return self._api_version

    @staticmethod
    def _safe_version(info: dict[str, Any]) -> dict[str, Any]:
        allowed = ("Version", "ApiVersion", "MinAPIVersion", "GitCommit", "GoVersion", "Os", "Arch", "KernelVersion", "BuildTime")
        result: dict[str, Any] = {}
        for key in allowed:
            value = info.get(key)
            if isinstance(value, (str, int, float)):
                result[key] = str(value)[:160]
        return result

    def version(self) -> dict[str, Any]:
        self._ensure_api_version()
        with self._lock:
            return dict(self._version_info or {})

    def probe(self) -> dict[str, Any]:
        if not self.enabled:
            return {
                "enabled": False,
                "configured": not self._configuration_error,
                "connected": False,
                "state": "invalid_configuration" if self._configuration_error else "disabled",
                "transport": "unix_socket",
                "read_only_client": True,
                "mutations_enabled": False,
            }
        try:
            ping = self._request("/_ping", versioned=False, expect_json=False).strip()
            if ping.upper() != "OK":
                raise DockerEngineError("invalid_daemon_response", "Docker Engine ping response is invalid")
            version = self.version()
            return {
                "enabled": True,
                "configured": True,
                "connected": True,
                "state": "connected",
                "transport": "unix_socket",
                "read_only_client": not self.mutations_enabled,
                "mutations_enabled": self.mutations_enabled,
                "api_version": version.get("ApiVersion"),
                "engine_version": version.get("Version"),
                "operating_system": version.get("Os"),
                "architecture": version.get("Arch"),
            }
        except DockerEngineError as exc:
            return {
                "enabled": True,
                "configured": True,
                "connected": False,
                "state": "disconnected",
                "transport": "unix_socket",
                "read_only_client": not self.mutations_enabled,
                "mutations_enabled": self.mutations_enabled,
                "error": {"code": exc.code, "message": exc.public_message},
            }

    @staticmethod
    def _safe_labels(value: Any) -> dict[str, str]:
        if not isinstance(value, dict):
            return {}
        labels: dict[str, str] = {}
        for index, (key, item) in enumerate(value.items()):
            if index >= 100:
                labels["_truncated"] = "true"
                break
            safe_key = str(key)[:160]
            if any(part in safe_key.lower().replace("-", "_") for part in _SENSITIVE_LABEL_PARTS):
                labels[safe_key] = "[REDACTED]"
            elif isinstance(item, (str, int, float, bool)):
                labels[safe_key] = str(item)[:256]
        return labels

    @staticmethod
    def _bounded_items(items: Any, limit: int, mapper) -> dict[str, Any]:
        if not isinstance(items, list):
            raise DockerEngineError("invalid_daemon_response", "Docker Engine returned an invalid resource list")
        safe_items = [mapper(item) for item in items[:limit] if isinstance(item, dict)]
        return {"items": safe_items, "count": len(safe_items), "truncated": len(items) > limit, "limit": limit}

    @staticmethod
    def _limit(value: int) -> int:
        return max(1, min(int(value), MAX_LIST_LIMIT))

    def list_containers(self, limit: int = 100) -> dict[str, Any]:
        limit = self._limit(limit)
        # Probe one extra record so a full page does not masquerade as the
        # entire inventory during container-replacement reconciliation.
        query = urlencode({"all": "1", "limit": str(limit + 1)})
        items = self._request(f"/containers/json?{query}")
        def map_item(item: dict[str, Any]) -> dict[str, Any]:
            ports = item.get("Ports") if isinstance(item.get("Ports"), list) else []
            mounts = item.get("Mounts") if isinstance(item.get("Mounts"), list) else []
            network_settings = item.get("NetworkSettings") if isinstance(item.get("NetworkSettings"), dict) else {}
            networks = network_settings.get("Networks") if isinstance(network_settings.get("Networks"), dict) else {}
            names = item.get("Names") if isinstance(item.get("Names"), list) else []
            return {
                "id": str(item.get("Id", ""))[:128],
                "names": [str(name).lstrip("/")[:160] for name in names[:20] if isinstance(name, str)],
                "image": str(item.get("Image", ""))[:256],
                "image_id": str(item.get("ImageID", ""))[:128],
                "command": str(item.get("Command", ""))[:512],
                "created": int(item.get("Created", 0) or 0),
                "state": str(item.get("State", "unknown"))[:40],
                "status": str(item.get("Status", ""))[:160],
                "ports": [{k: p.get(k) for k in ("PrivatePort", "PublicPort", "Type") if k in p} for p in ports[:40] if isinstance(p, dict)],
                "labels": self._safe_labels(item.get("Labels")),
                # Read-only metadata already supplied by Docker's list API.
                # Navigation stores only its hashes, never the raw mount paths.
                "mounts": [
                    {key: mount[key] for key in ("Type", "Source", "Destination", "RW") if key in mount and isinstance(mount[key], (str, bool))}
                    for mount in mounts[:64] if isinstance(mount, dict)
                ],
                "networks": sorted(str(name)[:128] for name in networks)[:64],
                "identity_metadata_truncated": len(ports) > 40 or len(mounts) > 64 or len(networks) > 64,
            }
        result = self._bounded_items(items, limit, map_item)
        ids = [item["id"] for item in result["items"]]
        result["inventory_complete"] = (
            not result["truncated"]
            and len(result["items"]) == len(items)
            and all(re.fullmatch(r"[a-fA-F0-9]{64}", value) for value in ids)
            and len(ids) == len(set(value.lower() for value in ids))
        )
        return result

    @staticmethod
    def validate_container_id(container_id: str) -> str:
        value = str(container_id or "").strip()
        if not _CONTAINER_ID_RE.fullmatch(value):
            raise DockerEngineError("invalid_container_id", "Container ID must be a 12-64 character hexadecimal Docker ID")
        return value

    def _container_action(self, container_id: str, action: str) -> dict[str, Any]:
        safe_id = self.validate_container_id(container_id)
        if action not in {"start", "stop", "restart"}:
            raise DockerEngineError("invalid_container_action", "Container action is not allowed")
        result = self._request(
            f"/containers/{safe_id}/{action}",
            method="POST",
            expect_json=False,
            accepted_statuses=(204, 304),
        )
        changed = not (isinstance(result, dict) and result.get("http_status") == 304)
        return {"container_id": safe_id, "action": action, "changed": changed}

    def start_container(self, container_id: str) -> dict[str, Any]:
        return self._container_action(container_id, "start")

    def stop_container(self, container_id: str) -> dict[str, Any]:
        return self._container_action(container_id, "stop")

    def restart_container(self, container_id: str) -> dict[str, Any]:
        return self._container_action(container_id, "restart")

    def inspect_container(self, container_id: str) -> dict[str, Any]:
        safe_id = self.validate_container_id(container_id)
        item = self._request(f"/containers/{safe_id}/json")
        if not isinstance(item, dict):
            raise DockerEngineError("invalid_daemon_response", "Docker Engine returned an invalid container detail")
        config = item.get("Config") if isinstance(item.get("Config"), dict) else {}
        state = item.get("State") if isinstance(item.get("State"), dict) else {}
        host_config = item.get("HostConfig") if isinstance(item.get("HostConfig"), dict) else {}
        restart_policy = host_config.get("RestartPolicy") if isinstance(host_config.get("RestartPolicy"), dict) else {}
        health = state.get("Health") if isinstance(state.get("Health"), dict) else {}
        mounts = item.get("Mounts") if isinstance(item.get("Mounts"), list) else []
        networks = item.get("NetworkSettings", {}).get("Networks", {}) if isinstance(item.get("NetworkSettings"), dict) else {}
        return {
            "id": str(item.get("Id", safe_id))[:128],
            "name": str(item.get("Name", "")).lstrip("/")[:160],
            "image": str(config.get("Image", ""))[:256],
            "created": str(item.get("Created", ""))[:80],
            "state": {key: state.get(key) for key in ("Status", "Running", "Paused", "Restarting", "OOMKilled", "Dead", "ExitCode", "StartedAt", "FinishedAt") if key in state},
            "restart_count": max(0, int(item.get("RestartCount", 0) or 0)),
            "restart_policy": {key: restart_policy.get(key) for key in ("Name", "MaximumRetryCount") if key in restart_policy},
            "health": {
                "status": str(health.get("Status"))[:40] if isinstance(health.get("Status"), str) else None,
                "failing_streak": max(0, int(health.get("FailingStreak", 0) or 0)),
                "available": isinstance(health.get("Status"), str),
            },
            "privileged": bool(host_config.get("Privileged", False)),
            "mounts": [
                {key: mount.get(key) for key in ("Type", "Source", "Destination", "Mode", "RW", "Propagation") if key in mount}
                for mount in mounts[:100] if isinstance(mount, dict)
            ],
            "networks": sorted(str(name)[:128] for name in networks.keys())[:50] if isinstance(networks, dict) else [],
            "labels": self._safe_labels(config.get("Labels")),
            "environment_keys": sorted(str(value).split("=", 1)[0][:128] for value in (config.get("Env") or [])[:200] if isinstance(value, str)),
        }

    def inspect_container_raw(self, container_id: str) -> dict[str, Any]:
        """Full Docker inspect document, for generating a Compose file. Contains
        environment values, so only admin-only endpoints may return it."""
        safe_id = self.validate_container_id(container_id)
        item = self._request(f"/containers/{safe_id}/json")
        if not isinstance(item, dict):
            raise DockerEngineError("invalid_daemon_response", "Docker Engine returned an invalid container detail")
        return item

    def inspect_image_raw(self, reference: str) -> dict[str, Any]:
        safe_reference = self.validate_image_reference(reference) if not _IMAGE_ID_RE.fullmatch(str(reference)) else str(reference)
        encoded = quote(safe_reference, safe="/:@._-")
        item = self._request(f"/images/{encoded}/json")
        if not isinstance(item, dict):
            raise DockerEngineError("invalid_daemon_response", "Docker Engine returned an invalid image detail")
        return item

    def _require_mutations(self, message: str) -> None:
        if not self.enabled:
            raise DockerEngineError("docker_engine_disabled", "Docker Engine integration is disabled")
        if not self.mutations_enabled:
            raise DockerEngineError("docker_mutations_disabled", message)

    def remove_container(self, container_id: str, force: bool = False) -> dict[str, Any]:
        """Delete a container. Volumes are never removed (v=0)."""
        self._require_mutations("Docker container actions are disabled")
        safe_id = self.validate_container_id(container_id)
        query = urlencode({"force": "1" if force else "0", "v": "0"})
        self._request(f"/containers/{safe_id}?{query}", method="DELETE", expect_json=False, accepted_statuses=(204,))
        return {"container_id": safe_id, "removed": True, "volumes_removed": False}

    def rename_container(self, container_id: str, new_name: str) -> dict[str, Any]:
        self._require_mutations("Docker container actions are disabled")
        safe_id = self.validate_container_id(container_id)
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", new_name or ""):
            raise DockerEngineError("invalid_container_name", "Container name is not valid")
        self._request(f"/containers/{safe_id}/rename?{urlencode({'name': new_name})}", method="POST", expect_json=False, accepted_statuses=(204,))
        return {"container_id": safe_id, "name": new_name}

    def prune_images(self) -> dict[str, Any]:
        """Remove every image no container uses (Docker's own rule), like docker image prune -a."""
        self._require_mutations("Docker image operations are disabled")
        query = urlencode({"filters": json.dumps({"dangling": ["false"]})})
        result = self._request(f"/images/prune?{query}", method="POST", accepted_statuses=(200,), timeout_seconds=300)
        deleted = result.get("ImagesDeleted") if isinstance(result, dict) and isinstance(result.get("ImagesDeleted"), list) else []
        reclaimed = result.get("SpaceReclaimed") if isinstance(result, dict) else 0
        return {
            "images_deleted": sum(1 for item in deleted if isinstance(item, dict) and item.get("Deleted")),
            "space_reclaimed_bytes": max(0, int(reclaimed or 0)),
        }

    def container_attachments(self, container_id: str) -> dict[str, Any]:
        """Return a bounded relationship view of a container's networks and mounts."""
        detail = self.inspect_container(container_id)
        safe_id = self.validate_container_id(container_id)
        raw = self._request(f"/containers/{safe_id}/json")
        network_map = {}
        if isinstance(raw, dict):
            settings = raw.get("NetworkSettings") if isinstance(raw.get("NetworkSettings"), dict) else {}
            network_map = settings.get("Networks") if isinstance(settings.get("Networks"), dict) else {}
        networks = []
        for name, item in list(network_map.items())[:50]:
            if not isinstance(item, dict):
                continue
            networks.append({
                "name": str(name)[:128],
                "network_id": str(item.get("NetworkID", ""))[:128],
                "endpoint_id": str(item.get("EndpointID", ""))[:128],
                "ipv4": str(item.get("IPAddress", ""))[:64],
                "ipv6": str(item.get("GlobalIPv6Address", ""))[:64],
                "aliases": [str(x)[:128] for x in (item.get("Aliases") or [])[:16] if isinstance(x, str)],
            })
        mounts = []
        for item in detail.get("mounts", [])[:100]:
            if not isinstance(item, dict):
                continue
            mounts.append({
                "type": str(item.get("Type", ""))[:32],
                "name": str(item.get("Name", ""))[:128] if item.get("Name") else None,
                "source": str(item.get("Source", ""))[:512],
                "destination": str(item.get("Destination", ""))[:512],
                "read_write": bool(item.get("RW", False)),
                "mode": str(item.get("Mode", ""))[:64],
                "propagation": str(item.get("Propagation", ""))[:64],
            })
        return {"container_id": safe_id, "container_name": detail.get("name", ""), "networks": networks, "mounts": mounts, "network_count": len(networks), "mount_count": len(mounts)}

    def volume_usage(self, name: str) -> dict[str, Any]:
        """Enumerate volume consumers; incomplete inventory fails closed."""
        safe_name = self.validate_volume_name(name)
        self.inspect_volume(safe_name)
        containers = self._request("/containers/json?all=1")
        if not isinstance(containers, list) or len(containers) > MAX_LIST_LIMIT:
            raise DockerEngineError("volume_usage_unknown", "Cannot verify volume consumers because container inventory is incomplete")
        consumers = []
        for item in containers:
            if not isinstance(item, dict):
                raise DockerEngineError("volume_usage_unknown", "Cannot verify volume consumers because container inventory is invalid")
            cid = self.validate_container_id(item.get("Id", ""))
            detail = self._request(f"/containers/{cid}/json")
            mounts = detail.get("Mounts") if isinstance(detail, dict) else None
            if not isinstance(mounts, list):
                raise DockerEngineError("volume_usage_unknown", "Cannot verify volume consumers because mount information is unavailable")
            for mount in mounts:
                if isinstance(mount, dict) and mount.get("Type") == "volume" and mount.get("Name") == safe_name:
                    consumers.append({"container_id": cid, "container_name": str(detail.get("Name", "")).lstrip("/")[:160], "destination": str(mount.get("Destination", ""))[:512], "read_write": bool(mount.get("RW", False)), "state": str((detail.get("State") or {}).get("Status", "unknown"))[:40]})
                    if len(consumers) >= 200:
                        raise DockerEngineError("volume_usage_unknown", "Volume consumer count exceeds the safe inspection limit")
        return {"name": safe_name, "in_use": bool(consumers), "consumer_count": len(consumers), "consumers": consumers, "complete": True}

    def connect_container_network(self, network: str, container_id: str, aliases: list[str] | None = None) -> dict[str, Any]:
        if not self.mutations_enabled:
            raise DockerEngineError("docker_mutations_disabled", "Docker network attachment operations are disabled")
        safe_network = self.validate_network_reference(network)
        safe_id = self.validate_container_id(container_id)
        if safe_network.lower() in {"bridge", "host", "none"}:
            raise DockerEngineError("reserved_network", "Built-in Docker networks cannot be changed through this operation")
        safe_aliases = []
        if aliases is not None and not isinstance(aliases, list):
            raise DockerEngineError("invalid_network_alias", "Network aliases are invalid")
        for alias in (aliases or [])[:16]:
            value = str(alias)
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", value):
                raise DockerEngineError("invalid_network_alias", "Network alias is invalid")
            safe_aliases.append(value)
        network_details = self.inspect_network(safe_network)
        if str(network_details.get("name", "")).lower() in {"bridge", "host", "none"}:
            raise DockerEngineError("reserved_network", "Built-in Docker networks cannot be changed through this operation")
        network_id = str(network_details.get("id", ""))
        if not re.fullmatch(r"[a-fA-F0-9]{12,64}", network_id):
            raise DockerEngineError("network_usage_unknown", "Docker network identifier could not be verified")
        payload = {"Container": safe_id, "EndpointConfig": {"Aliases": safe_aliases}}
        self._request(f"/networks/{quote(network_id, safe='')}/connect", method="POST", accepted_statuses=(200, 201), json_body=payload)
        return {"network": safe_network, "network_id": network_id, "container_id": safe_id, "connected": True, "aliases": safe_aliases}

    def disconnect_container_network(self, network: str, container_id: str) -> dict[str, Any]:
        if not self.mutations_enabled:
            raise DockerEngineError("docker_mutations_disabled", "Docker network attachment operations are disabled")
        safe_network = self.validate_network_reference(network)
        safe_id = self.validate_container_id(container_id)
        if safe_network.lower() in {"bridge", "host", "none"}:
            raise DockerEngineError("reserved_network", "Built-in Docker networks cannot be changed through this operation")
        network_details = self.inspect_network(safe_network)
        if str(network_details.get("name", "")).lower() in {"bridge", "host", "none"}:
            raise DockerEngineError("reserved_network", "Built-in Docker networks cannot be changed through this operation")
        network_id = str(network_details.get("id", ""))
        if not re.fullmatch(r"[a-fA-F0-9]{12,64}", network_id):
            raise DockerEngineError("network_usage_unknown", "Docker network identifier could not be verified")
        payload = {"Container": safe_id, "Force": False}
        self._request(f"/networks/{quote(network_id, safe='')}/disconnect", method="POST", accepted_statuses=(200, 204), expect_json=False, json_body=payload)
        return {"network": safe_network, "network_id": network_id, "container_id": safe_id, "disconnected": True}

    def container_stats(self, container_id: str) -> dict[str, Any]:
        """Return one non-streaming, real Docker stats sample for a container."""
        from app.services.docker_container_insights import parse_container_stats

        safe_id = self.validate_container_id(container_id)
        payload = self._request(f"/containers/{safe_id}/stats?stream=false")
        if not isinstance(payload, dict):
            raise DockerEngineError("invalid_daemon_response", "Docker Engine returned invalid container statistics")
        return {"container_id": safe_id, "stats": parse_container_stats(payload)}

    def container_logs(self, container_id: str, tail: int = 200, timestamps: bool = True) -> dict[str, Any]:
        """Read a bounded tail of logs; never stream indefinitely or persist log text."""
        from app.services.docker_container_insights import decode_docker_log_stream

        safe_id = self.validate_container_id(container_id)
        try:
            safe_tail = max(1, min(int(tail), 500))
        except (TypeError, ValueError):
            safe_tail = 200
        query = urlencode({"stdout": "1", "stderr": "1", "timestamps": "1" if timestamps else "0", "tail": str(safe_tail)})
        body = self._request(
            f"/containers/{safe_id}/logs?{query}",
            expect_json=False,
            raw_bytes=True,
            max_bytes=MAX_LOG_RESPONSE_BYTES,
        )
        if not isinstance(body, bytes):
            raise DockerEngineError("invalid_daemon_response", "Docker Engine returned invalid container logs")
        result = decode_docker_log_stream(body, max_lines=safe_tail)
        result.update({"container_id": safe_id, "tail": safe_tail, "timestamps": bool(timestamps), "bytes": len(body)})
        return result

    @staticmethod
    def validate_image_reference(reference: str) -> str:
        value = str(reference or "").strip()
        if not _IMAGE_REFERENCE_RE.fullmatch(value) or ".." in value or any(ord(ch) < 32 for ch in value):
            raise DockerEngineError("invalid_image_reference", "Image reference is invalid")
        return value

    @staticmethod
    def validate_image_tag(tag: str | None) -> str | None:
        if tag is None or tag == "":
            return None
        value = str(tag).strip()
        if not _IMAGE_TAG_RE.fullmatch(value):
            raise DockerEngineError("invalid_image_tag", "Image tag is invalid")
        return value

    def list_images(self, limit: int = 100, all_images: bool = False) -> dict[str, Any]:
        limit = self._limit(limit)
        query = urlencode({"all": "1" if all_images else "0"})
        items = self._request(f"/images/json?{query}")
        def map_item(item: dict[str, Any]) -> dict[str, Any]:
            tags = item.get("RepoTags") if isinstance(item.get("RepoTags"), list) else []
            return {
                "id": str(item.get("Id", ""))[:160],
                "tags": [str(tag)[:256] for tag in tags[:40]],
                "created": int(item.get("Created", 0) or 0),
                "size_bytes": max(0, int(item.get("Size", 0) or 0)),
                "containers": (
                    max(0, int(item.get("Containers")))
                    if isinstance(item.get("Containers"), int) and int(item.get("Containers")) >= 0
                    else None
                ),
            }
        return self._bounded_items(items, limit, map_item)

    def inspect_image(self, reference: str) -> dict[str, Any]:
        safe_reference = self.validate_image_reference(reference)
        encoded = quote(safe_reference, safe="/:@._-")
        item = self._request(f"/images/{encoded}/json")
        if not isinstance(item, dict):
            raise DockerEngineError("invalid_daemon_response", "Docker Engine returned invalid image details")
        config = item.get("Config") if isinstance(item.get("Config"), dict) else {}
        rootfs = item.get("RootFS") if isinstance(item.get("RootFS"), dict) else {}
        layers = rootfs.get("Layers") if isinstance(rootfs.get("Layers"), list) else []
        return {
            "id": str(item.get("Id", ""))[:160],
            "parent_id": str(item.get("Parent", ""))[:160],
            "tags": [str(value)[:256] for value in (item.get("RepoTags") or [])[:40] if isinstance(value, str)],
            "digests": [str(value)[:320] for value in (item.get("RepoDigests") or [])[:40] if isinstance(value, str)],
            "created": str(item.get("Created", ""))[:80],
            "size_bytes": max(0, int(item.get("Size", 0) or 0)),
            "virtual_size_bytes": max(0, int(item.get("VirtualSize", 0) or 0)),
            "architecture": str(item.get("Architecture", ""))[:40],
            "os": str(item.get("Os", ""))[:40],
            "author": str(item.get("Author", ""))[:160],
            "layer_count": len(layers),
            "labels": self._safe_labels(config.get("Labels")),
            "rootfs_type": str(rootfs.get("Type", ""))[:40],
        }

    def pull_image(self, reference: str, tag: str | None = None, on_progress=None) -> dict[str, Any]:
        if not self.enabled:
            raise DockerEngineError("docker_engine_disabled", "Docker Engine integration is disabled")
        if not self.mutations_enabled:
            raise DockerEngineError("docker_mutations_disabled", "Docker image operations are disabled")
        safe_reference = self.validate_image_reference(reference)
        safe_tag = self.validate_image_tag(tag)
        if "@sha256:" in safe_reference and safe_tag:
            raise DockerEngineError("invalid_image_tag", "A digest reference cannot be combined with a tag")
        query = {"fromImage": safe_reference}
        if safe_tag:
            query["tag"] = safe_tag
        progress_buffer = bytearray()
        messages: list[dict[str, Any]] = []
        layer_state: dict[str, dict[str, Any]] = {}
        errors: list[str] = []
        parsed_message_count = 0

        def consume_line(raw_line: bytes) -> None:
            nonlocal parsed_message_count
            if not raw_line.strip():
                return
            try:
                message = json.loads(raw_line.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                raise DockerEngineError("invalid_pull_response", "Docker Engine returned an invalid image-pull stream")
            if not isinstance(message, dict):
                return
            parsed_message_count += 1
            error_text = message.get("error")
            error_detail = message.get("errorDetail") if isinstance(message.get("errorDetail"), dict) else {}
            if error_text or error_detail.get("message"):
                errors.append("Docker Engine could not pull the requested image")
                return
            layer_id = str(message.get("id", ""))[:128]
            status = str(message.get("status", ""))[:160]
            detail = message.get("progressDetail") if isinstance(message.get("progressDetail"), dict) else {}
            current = detail.get("current") if isinstance(detail.get("current"), int) else None
            total = detail.get("total") if isinstance(detail.get("total"), int) else None
            percent = round(current * 100 / total, 1) if current is not None and total and total > 0 else None
            if layer_id:
                layer_state[layer_id] = {"id": layer_id, "status": status, "current": current, "total": total, "percent": percent}
            if len(messages) < 100:
                messages.append({"id": layer_id, "status": status})
            if callable(on_progress):
                try:
                    on_progress({"phase": "pulling", "layer": layer_id or None, "status": status, "current": current, "total": total, "percent": percent})
                except Exception:
                    pass

        def consume(chunk: bytes) -> None:
            progress_buffer.extend(chunk)
            while b"\n" in progress_buffer:
                raw_line, _, remainder = progress_buffer.partition(b"\n")
                progress_buffer[:] = remainder
                consume_line(raw_line)

        self._request(
            f"/images/create?{urlencode(query)}",
            method="POST",
            expect_json=False,
            raw_bytes=True,
            accepted_statuses=(200,),
            max_bytes=MAX_PULL_RESPONSE_BYTES,
            timeout_seconds=180.0,
            on_chunk=consume,
        )
        if progress_buffer.strip():
            final_line = bytes(progress_buffer)
            progress_buffer.clear()
            consume_line(final_line)
        if errors:
            raise DockerEngineError("image_pull_failed", errors[0])
        if parsed_message_count == 0:
            raise DockerEngineError("invalid_pull_response", "Docker Engine returned an empty image-pull response")
        return {
            "reference": safe_reference,
            "tag": safe_tag,
            "status": "downloaded",
            "layers": list(layer_state.values())[:100],
            "messages": messages[-20:],
            "layer_count": len(layer_state),
        }

    def remove_image(self, reference: str) -> dict[str, Any]:
        if not self.enabled:
            raise DockerEngineError("docker_engine_disabled", "Docker Engine integration is disabled")
        if not self.mutations_enabled:
            raise DockerEngineError("docker_mutations_disabled", "Docker image operations are disabled")
        safe_reference = self.validate_image_reference(reference)
        details = self.inspect_image(safe_reference)
        image_id = str(details.get("id", ""))
        if not _IMAGE_ID_RE.fullmatch(image_id):
            raise DockerEngineError("invalid_daemon_response", "Docker Engine returned an invalid image identifier")
        inventory = self.list_images(limit=MAX_LIST_LIMIT, all_images=True)
        if inventory.get("truncated"):
            raise DockerEngineError("image_usage_unknown", "Cannot safely remove image while image inventory is incomplete")
        summary = next((item for item in inventory.get("items", []) if item.get("id") == image_id), None)
        if summary is None or summary.get("containers") is None:
            raise DockerEngineError("image_usage_unknown", "Docker Engine cannot confirm whether this image is in use")
        if summary["containers"] > 0:
            raise DockerEngineError("image_in_use", "Image is used by one or more containers and cannot be removed")
        encoded = quote(safe_reference, safe="/:@._-")
        query = urlencode({"force": "0", "noprune": "1"})
        result = self._request(
            f"/images/{encoded}?{query}",
            method="DELETE",
            accepted_statuses=(200,),
        )
        items = result if isinstance(result, list) else []
        changes = []
        for item in items[:50]:
            if isinstance(item, dict):
                changes.append({"deleted": str(item.get("Deleted", ""))[:160], "untagged": str(item.get("Untagged", ""))[:256]})
        return {"reference": safe_reference, "image_id": image_id, "removed": True, "changes": changes}

    def list_networks(self, limit: int = 100) -> dict[str, Any]:
        limit = self._limit(limit)
        items = self._request("/networks")
        def map_item(item: dict[str, Any]) -> dict[str, Any]:
            containers = item.get("Containers") if isinstance(item.get("Containers"), dict) else {}
            return {
                "id": str(item.get("Id", ""))[:128],
                "name": str(item.get("Name", ""))[:160],
                "driver": str(item.get("Driver", ""))[:80],
                "scope": str(item.get("Scope", ""))[:40],
                "internal": bool(item.get("Internal", False)),
                "attachable": bool(item.get("Attachable", False)),
                "container_count": len(containers),
            }
        return self._bounded_items(items, limit, map_item)

    def list_volumes(self, limit: int = 100) -> dict[str, Any]:
        limit = self._limit(limit)
        payload = self._request("/volumes")
        items = payload.get("Volumes") if isinstance(payload, dict) else None
        if items is None and isinstance(payload, dict):
            items = []
        def map_item(item: dict[str, Any]) -> dict[str, Any]:
            return {
                "name": str(item.get("Name", ""))[:256],
                "driver": str(item.get("Driver", ""))[:80],
                "scope": str(item.get("Scope", ""))[:40],
                "created_at": str(item.get("CreatedAt", ""))[:80],
                "labels": self._safe_labels(item.get("Labels")),
                "options": self._safe_labels(item.get("Options")),
            }
        return self._bounded_items(items, limit, map_item)


    @staticmethod
    def validate_network_reference(reference: str) -> str:
        value = str(reference or "").strip()
        if not re.fullmatch(r"(?:[a-fA-F0-9]{12,64}|[A-Za-z0-9][A-Za-z0-9_.-]{0,127})", value):
            raise DockerEngineError("invalid_network_reference", "Docker network reference is invalid")
        return value

    @staticmethod
    def validate_volume_name(name: str) -> str:
        value = str(name or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", value):
            raise DockerEngineError("invalid_volume_name", "Docker volume name is invalid")
        return value

    def inspect_network(self, reference: str) -> dict[str, Any]:
        safe = self.validate_network_reference(reference)
        item = self._request(f"/networks/{quote(safe, safe='')}")
        if not isinstance(item, dict):
            raise DockerEngineError("invalid_daemon_response", "Docker Engine returned an invalid network")
        containers_raw = item.get("Containers")
        containers = containers_raw if isinstance(containers_raw, dict) else None
        ipam = item.get("IPAM") if isinstance(item.get("IPAM"), dict) else {}
        config = ipam.get("Config") if isinstance(ipam.get("Config"), list) else []
        return {
            "id": str(item.get("Id", ""))[:128],
            "name": str(item.get("Name", ""))[:128],
            "driver": str(item.get("Driver", ""))[:40],
            "scope": str(item.get("Scope", ""))[:32],
            "internal": bool(item.get("Internal", False)),
            "attachable": bool(item.get("Attachable", False)),
            "ingress": bool(item.get("Ingress", False)),
            "enable_ipv6": bool(item.get("EnableIPv6", False)),
            "container_count": len(containers) if containers is not None else None,
            "containers": [
                {"id": str(cid)[:128], "name": str(data.get("Name", ""))[:128], "endpoint_id": str(data.get("EndpointID", ""))[:128], "ipv4": str(data.get("IPv4Address", ""))[:64]}
                for cid, data in list(containers.items())[:100] if isinstance(data, dict)
            ] if containers is not None else [],
            "ipam": [{"subnet": str(x.get("Subnet", ""))[:64], "gateway": str(x.get("Gateway", ""))[:64]} for x in config[:16] if isinstance(x, dict)],
            "labels": self._safe_labels(item.get("Labels")),
        }

    def create_network(self, name: str, internal: bool = False, labels: dict[str, str] | None = None) -> dict[str, Any]:
        if not self.mutations_enabled:
            raise DockerEngineError("docker_mutations_disabled", "Docker network operations are disabled")
        safe_name = self.validate_volume_name(name)
        payload = {"Name": safe_name, "Driver": "bridge", "CheckDuplicate": True, "Internal": bool(internal), "Attachable": False, "Labels": self._safe_labels(labels or {})}
        result = self._request("/networks/create", method="POST", accepted_statuses=(201,), json_body=payload)
        if not isinstance(result, dict) or not re.fullmatch(r"[a-fA-F0-9]{12,64}", str(result.get("Id", ""))):
            raise DockerEngineError("invalid_daemon_response", "Docker Engine did not return a valid network identifier")
        return {"id": str(result["Id"]), "name": safe_name, "driver": "bridge", "created": True, "warning": "Network is created but no containers are attached."}

    def remove_network(self, reference: str) -> dict[str, Any]:
        if not self.mutations_enabled:
            raise DockerEngineError("docker_mutations_disabled", "Docker network operations are disabled")
        safe = self.validate_network_reference(reference)
        if safe.lower() in {"bridge", "host", "none"}:
            raise DockerEngineError("reserved_network", "Built-in Docker networks cannot be removed")
        details = self.inspect_network(safe)
        if details["name"].lower() in {"bridge", "host", "none"}:
            raise DockerEngineError("reserved_network", "Built-in Docker networks cannot be removed")
        if not isinstance(details.get("container_count"), int):
            raise DockerEngineError("network_usage_unknown", "Cannot safely remove network because attached containers could not be verified")
        if details["container_count"] != 0:
            raise DockerEngineError("network_in_use", "Network is attached to one or more containers")
        if not re.fullmatch(r"[a-fA-F0-9]{12,64}", str(details.get("id", ""))):
            raise DockerEngineError("network_usage_unknown", "Cannot safely remove network because its identifier could not be verified")
        self._request(f"/networks/{quote(details['id'], safe='')}", method="DELETE", expect_json=False, accepted_statuses=(204,))
        return {"id": details["id"], "name": details["name"], "removed": True}

    def inspect_volume(self, name: str) -> dict[str, Any]:
        safe = self.validate_volume_name(name)
        item = self._request(f"/volumes/{quote(safe, safe='')}")
        if not isinstance(item, dict):
            raise DockerEngineError("invalid_daemon_response", "Docker Engine returned an invalid volume")
        usage = item.get("UsageData") if isinstance(item.get("UsageData"), dict) else {}
        return {
            "name": str(item.get("Name", safe))[:128],
            "driver": str(item.get("Driver", ""))[:80],
            "scope": str(item.get("Scope", ""))[:40],
            "mountpoint": str(item.get("Mountpoint", ""))[:512],
            "created_at": str(item.get("CreatedAt", ""))[:80],
            "labels": self._safe_labels(item.get("Labels")),
            "options": self._safe_labels(item.get("Options")),
            "usage_ref_count": usage.get("RefCount") if isinstance(usage.get("RefCount"), int) else None,
            "usage_size_bytes": usage.get("Size") if isinstance(usage.get("Size"), int) and usage.get("Size") >= 0 else None,
        }

    def create_volume(self, name: str, labels: dict[str, str] | None = None, *, driver: str = "local") -> dict[str, Any]:
        if not self.mutations_enabled:
            raise DockerEngineError("docker_mutations_disabled", "Docker volume operations are disabled")
        safe_name = self.validate_volume_name(name)
        if driver != "local":
            raise DockerEngineError("unsupported_volume_driver", "Only the local volume driver is currently supported")
        payload = {"Name": safe_name, "Driver": "local", "Labels": self._safe_labels(labels or {})}
        result = self._request("/volumes/create", method="POST", accepted_statuses=(201,), json_body=payload)
        if not isinstance(result, dict) or result.get("Name") != safe_name:
            raise DockerEngineError("invalid_daemon_response", "Docker Engine did not return the created volume")
        return {"name": safe_name, "driver": "local", "created": True}

    def _volume_mount_usage(self, name: str) -> int:
        # Do not rely solely on UsageData.RefCount: it may be unavailable or stale.
        containers = self._request("/containers/json?all=1")
        if not isinstance(containers, list) or len(containers) > MAX_LIST_LIMIT:
            raise DockerEngineError("volume_usage_unknown", "Cannot safely remove volume because container inventory is incomplete")
        used = 0
        for item in containers:
            if not isinstance(item, dict):
                raise DockerEngineError("volume_usage_unknown", "Cannot safely remove volume because container inventory is invalid")
            cid = self.validate_container_id(item.get("Id", ""))
            inspect = self._request(f"/containers/{cid}/json")
            mounts = inspect.get("Mounts") if isinstance(inspect, dict) else None
            if not isinstance(mounts, list):
                raise DockerEngineError("volume_usage_unknown", "Cannot safely remove volume because mount usage could not be verified")
            for mount in mounts:
                if isinstance(mount, dict) and mount.get("Type") == "volume" and mount.get("Name") == name:
                    used += 1
        return used

    def remove_volume(self, name: str) -> dict[str, Any]:
        if not self.mutations_enabled:
            raise DockerEngineError("docker_mutations_disabled", "Docker volume operations are disabled")
        safe_name = self.validate_volume_name(name)
        self.inspect_volume(safe_name)
        try:
            references = self._volume_mount_usage(safe_name)
        except DockerEngineError as exc:
            if exc.code == "volume_usage_unknown":
                raise
            raise DockerEngineError("volume_usage_unknown", "Cannot safely remove volume because container usage could not be verified") from exc
        if references > 0:
            raise DockerEngineError("volume_in_use", "Volume is mounted by one or more containers")
        self._request(f"/volumes/{quote(safe_name, safe='')}", method="DELETE", expect_json=False, accepted_statuses=(204,))
        return {"name": safe_name, "removed": True}
