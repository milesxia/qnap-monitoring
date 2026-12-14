from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

from app.services.compose_discovery import ComposeProjectDiscovery
from app.services.compose_editor import ComposeEditorError, ComposeProjectEditor, validate_compose_yaml


PROJECT_ID_RE = re.compile(r"^[0-9a-f]{20}$")
# Compose's own rule for project names.
PROJECT_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,127}$")
CONFIG_FILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\.(?:ya?ml)$")
SERVICE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
MAX_TIMEOUT_SECONDS = 600
DEFAULT_TIMEOUT_SECONDS = 120
MAX_PREVIEW_CONTAINERS = 200


class ComposeOperationError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400, **details: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details


def _enabled_from_env(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    value = raw.strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off", ""}:
        return False
    return False


def _bounded_timeout(value: Any) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = DEFAULT_TIMEOUT_SECONDS
    return max(1, min(parsed, MAX_TIMEOUT_SECONDS))


class ComposeProjectOperations:
    """Run safe Compose project lifecycle actions through the persistent task queue.

    Operations are limited to projects discovered below configured Compose roots.
    Docker mutations must be enabled; QNAP_COMPOSE_OPERATIONS_ENABLED=false
    switches Compose actions off on their own. Compose CLI calls use
    the configured local Unix socket only; shell execution and remote contexts are
    not supported.
    """

    def __init__(
        self,
        engine: Any,
        discovery: ComposeProjectDiscovery,
        editor: ComposeProjectEditor,
        *,
        cli_timeout: float = 30.0,
    ) -> None:
        self.engine = engine
        self.discovery = discovery
        self.editor = editor
        self.cli_timeout = max(1.0, min(float(cli_timeout), 60.0))

    @classmethod
    def from_environment(
        cls,
        engine: Any,
        discovery: ComposeProjectDiscovery,
        editor: ComposeProjectEditor,
    ) -> "ComposeProjectOperations":
        try:
            timeout = float(os.environ.get("QNAP_COMPOSE_CLI_TIMEOUT", "30"))
        except (TypeError, ValueError):
            timeout = 30.0
        return cls(engine, discovery, editor, cli_timeout=timeout)

    def register(self, tasks: Any) -> None:
        tasks.register_handler("compose.up", self._up)
        tasks.register_handler("compose.down", self._down)
        tasks.register_handler("compose.restart", self._restart)

    def _require_engine(self, *, mutations: bool) -> None:
        if self.engine is None or not getattr(self.engine, "enabled", False):
            raise ComposeOperationError("docker_engine_disabled", "Docker Engine integration is disabled", 503)
        if mutations:
            if not getattr(self.engine, "mutations_enabled", False):
                raise ComposeOperationError(
                    "docker_mutations_disabled",
                    "Compose lifecycle actions require QNAP_DOCKER_MUTATIONS_ENABLED=true",
                    409,
                )
            # On by default like the other Docker actions (operators and admins only).
            if not _enabled_from_env("QNAP_COMPOSE_OPERATIONS_ENABLED", True):
                raise ComposeOperationError(
                    "compose_operations_disabled",
                    "Compose lifecycle actions require QNAP_COMPOSE_OPERATIONS_ENABLED=true",
                    409,
                )

    def _cli_command(self) -> list[str]:
        command = self.editor._compose_cli_command()
        if not command:
            raise ComposeOperationError(
                "compose_cli_unavailable",
                "Docker Compose CLI is unavailable inside the monitoring container; configure QNAP_COMPOSE_CLI",
                503,
            )
        return list(command)

    def _docker_environment(self) -> dict[str, str]:
        # Keep the subprocess environment deliberately small. In particular,
        # do not leak the monitoring application's own QNAP_ADMIN_PASSWORD or
        # other app secrets into Compose interpolation. Project .env files are
        # still read by Compose from the selected project directory.
        allowed = {
            "PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TZ",
            "TMPDIR", "SSL_CERT_FILE", "SSL_CERT_DIR", "DOCKER_CONFIG",
            "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy",
            "https_proxy", "no_proxy",
        }
        env = {key: value for key, value in os.environ.items() if key in allowed}
        socket_path = str(getattr(self.engine, "socket_path", "/var/run/docker.sock"))
        env["DOCKER_HOST"] = "unix://" + socket_path
        # Never inherit a saved Docker context or TLS endpoint override.
        for key in ("DOCKER_CONTEXT", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH"):
            env.pop(key, None)
        return env

    def _run_cli(
        self,
        args: list[str],
        directory: Path,
        *,
        timeout: float,
        capture: bool = True,
    ) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(
                args,
                cwd=str(directory),
                env=self._docker_environment(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
                stderr=subprocess.PIPE if capture else subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=max(1.0, min(float(timeout), MAX_TIMEOUT_SECONDS)),
                check=False,
                shell=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ComposeOperationError("compose_command_timeout", "Docker Compose command timed out", 504) from exc
        except OSError as exc:
            raise ComposeOperationError("compose_cli_execution_failed", "Docker Compose CLI could not be executed", 503) from exc

    def _resolve_target(self, project_id: str, filename: str | None) -> tuple[dict[str, Any], Path, str]:
        if not PROJECT_ID_RE.fullmatch(project_id or ""):
            raise ComposeOperationError("invalid_project_id", "Invalid Compose project identifier", 422)
        try:
            project = self.editor._resolve_project(project_id, self.discovery, self.engine)
            path, selected = self.editor._compose_path(project, filename)
        except ComposeEditorError as exc:
            raise ComposeOperationError(exc.code, exc.message, exc.status_code, **exc.details) from exc
        directory = Path(str(project.get("directory", "")))
        try:
            canonical = directory.resolve(strict=True)
        except OSError as exc:
            raise ComposeOperationError("project_directory_unavailable", "Compose project directory is unavailable", 404) from exc
        if canonical != directory or not canonical.is_dir():
            raise ComposeOperationError("project_path_changed", "Compose project path changed; refresh discovery", 409)
        return project, path, selected

    def _protected_project_names(self) -> set[str]:
        raw = os.environ.get("QNAP_COMPOSE_PROTECTED_PROJECTS", "qnap-monitoring")
        return {item.strip().casefold() for item in raw.split(",") if item.strip()}

    def _is_protected(self, project: dict[str, Any], containers: list[dict[str, Any]]) -> bool:
        project_name = str(project.get("project_name", "")).casefold()
        if project_name in self._protected_project_names():
            return True
        management_name = os.environ.get("QNAP_MANAGEMENT_CONTAINER_NAME", "qnap-monitoring").strip().lstrip("/").casefold()
        host_id = os.environ.get("HOSTNAME", "").strip().lower()
        for item in containers:
            name = str(item.get("name", "")).lstrip("/").casefold()
            container_id = str(item.get("id", "")).lower()
            if management_name and name == management_name:
                return True
            if host_id and len(host_id) >= 8 and container_id.startswith(host_id):
                return True
        return False

    def validate_target(self, project_id: str, filename: str | None = None) -> dict[str, Any]:
        """Validate a queued request without starting a Docker operation."""
        self._require_engine(mutations=True)
        self._cli_command()
        project, path, selected = self._resolve_target(project_id, filename)
        return {
            "project_id": project_id,
            "project_name": str(project.get("project_name", ""))[:128],
            "file": selected,
            "directory": str(path.parent),
        }

    @staticmethod
    def compose_files(project: dict[str, Any] | None, selected: str) -> list[str]:
        """Every file the project was deployed with, in order.

        Container Station deploys its applications with docker-compose.yml plus
        docker-compose.resource.yml (CPU and memory limits). Compose records the
        files in the com.docker.compose.project.config_files label; passing only
        the main file would silently drop the limits on the next rebuild. Only
        regular files directly in the project directory are used, and the file
        being edited is always included.
        """
        files: list[str] = []
        directory = Path(str((project or {}).get("directory", "")))
        for container in (project or {}).get("containers", []) or []:
            raw = str(container.get("config_files") or "")
            if not raw:
                continue
            for item in raw.split(","):
                item = item.strip()
                if not item:
                    continue
                path = Path(item)
                if not path.is_absolute() or not CONFIG_FILE_RE.fullmatch(path.name):
                    continue
                try:
                    same_directory = os.path.normpath(str(path.parent.resolve(strict=False))) == os.path.normpath(str(directory))
                    candidate = directory / path.name
                    regular = same_directory and candidate.is_file() and not candidate.is_symlink()
                except OSError:
                    regular = False
                if regular and path.name not in files:
                    files.append(path.name)
            break
        if selected not in files:
            files.insert(0, selected)
        return files[:8]

    @staticmethod
    def compose_project_name(project: dict[str, Any] | None) -> str:
        name = str((project or {}).get("project_name", "")).strip()
        return name if PROJECT_NAME_RE.fullmatch(name) else ""

    def _compose_base(self, directory: Path, filename: str, project: dict[str, Any] | None = None) -> list[str]:
        command = self._cli_command()
        name = self.compose_project_name(project)
        if name:
            # Same project name as the running containers, or Compose would start a second copy.
            command += ["-p", name]
        for item in self.compose_files(project, filename):
            command += ["-f", item]
        return command + ["--project-directory", str(directory)]

    def _load_and_validate(self, project_id: str, filename: str | None) -> tuple[dict[str, Any], Path, str, list[str]]:
        project, path, selected = self._resolve_target(project_id, filename)
        try:
            read_result = self.editor.read_yaml(project_id, self.discovery, self.engine, selected)
            content = read_result.get("content", "")
            structural = validate_compose_yaml(content)
        except ComposeEditorError as exc:
            raise ComposeOperationError(exc.code, exc.message, exc.status_code, **exc.details) from exc
        except UnicodeError as exc:
            raise ComposeOperationError("invalid_encoding", "Compose file is not valid UTF-8", 422) from exc
        services = structural.get("services", [])
        if not services:
            raise ComposeOperationError("services_required", "Compose document has no services", 422)
        directory = Path(project["directory"])
        base = self._compose_base(directory, selected, project)
        config = self._run_cli(base + ["config", "--quiet"], directory, timeout=self.cli_timeout)
        if config.returncode != 0:
            raise ComposeOperationError("compose_config_invalid", "Docker Compose configuration validation failed", 422)
        service_result = self._run_cli(base + ["config", "--services"], directory, timeout=self.cli_timeout)
        if service_result.returncode != 0:
            raise ComposeOperationError("compose_services_unavailable", "Compose service inventory could not be read", 502)
        names = [line.strip() for line in (service_result.stdout or "").splitlines() if line.strip()]
        names = [name for name in names if SERVICE_NAME_RE.fullmatch(name)][:100]
        if not names:
            raise ComposeOperationError("compose_services_unavailable", "Compose service inventory is empty or invalid", 422)
        return project, path, selected, names

    def _list_project_containers(self, directory: Path, filename: str, project: dict[str, Any] | None = None) -> tuple[list[dict[str, Any]], bool]:
        base = self._compose_base(directory, filename, project)
        result = self._run_cli(base + ["ps", "--all", "--format", "json"], directory, timeout=self.cli_timeout)
        if result.returncode != 0:
            raise ComposeOperationError("compose_container_inventory_failed", "Compose container inventory could not be read", 502)
        output = (result.stdout or "").strip()
        if not output:
            return [], False
        try:
            parsed = json.loads(output)
            raw_items = parsed if isinstance(parsed, list) else [parsed]
        except json.JSONDecodeError:
            raw_items = []
            for line in output.splitlines():
                try:
                    item = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ComposeOperationError("compose_container_inventory_invalid", "Compose returned an invalid container inventory", 502) from exc
                raw_items.append(item)
        if not all(isinstance(item, dict) for item in raw_items):
            raise ComposeOperationError("compose_container_inventory_invalid", "Compose returned an invalid container inventory", 502)
        safe: list[dict[str, Any]] = []
        for item in raw_items[:MAX_PREVIEW_CONTAINERS]:
            safe.append({
                "id": str(item.get("ID", item.get("Id", item.get("id", ""))))[:64],
                "name": str(item.get("Name", item.get("name", ""))).lstrip("/")[:128],
                "service": str(item.get("Service", item.get("service", "")))[:128],
                "state": str(item.get("State", item.get("state", "unknown")))[:40],
                "health": str(item.get("Health", item.get("health", "")))[:40] or None,
            })
        return safe, len(raw_items) > MAX_PREVIEW_CONTAINERS

    def preview(self, project_id: str, operation: str, filename: str | None = None) -> dict[str, Any]:
        self._require_engine(mutations=False)
        if operation not in {"up", "down", "restart"}:
            raise ComposeOperationError("invalid_compose_operation", "Compose operation must be up, down, or restart", 422)
        project, path, selected, services = self._load_and_validate(project_id, filename)
        containers, truncated = self._list_project_containers(path.parent, selected, project)
        protected = self._is_protected(project, containers)
        effects = {
            "up": {
                "creates_or_reconciles_containers": True,
                "may_pull_missing_images": True,
                "builds_images": False,
                "removes_orphans": False,
                "removes_volumes": False,
                "removes_images": False,
                "modifies_compose_files": False,
            },
            "restart": {
                "restarts_existing_project_containers": True,
                "recreates_containers": False,
                "removes_volumes": False,
                "modifies_compose_files": False,
            },
            "down": {
                "stops_and_removes_project_containers": True,
                "removes_default_project_networks": True,
                "removes_volumes": False,
                "removes_images": False,
                "removes_orphans": False,
                "modifies_compose_files": False,
                "modifies_env_file": False,
            },
        }[operation]
        return {
            "project_id": project_id,
            "project_name": str(project.get("project_name", ""))[:128],
            "directory": str(path.parent),
            "file": selected,
            "files": self.compose_files(project, selected),
            "compose_project_name": self.compose_project_name(project),
            "operation": operation,
            "services": services,
            "containers": containers,
            "container_count": len(containers),
            "container_inventory_truncated": truncated,
            "protected_project": protected,
            "operation_allowed": not protected,
            "confirmation_required": operation == "down",
            "effects": effects,
        }

    async def _execute(self, operation: str, request: dict[str, Any], progress) -> dict[str, Any]:
        self._require_engine(mutations=True)
        project_id = str(request.get("project_id", ""))
        filename = request.get("file")
        timeout = _bounded_timeout(request.get("timeout", DEFAULT_TIMEOUT_SECONDS))
        if operation == "down" and request.get("confirm") is not True:
            raise ComposeOperationError("confirmation_required", "Compose Down requires explicit confirm=true", 400)
        plan = await asyncio.to_thread(self.preview, project_id, operation, filename)
        if plan.get("protected_project"):
            raise ComposeOperationError(
                "protected_compose_project",
                "This Compose project contains or identifies the monitoring application and cannot be managed from itself",
                409,
            )
        identity_before = {"status": "not_applicable"}
        if operation == "up":
            identity_before = await self._reconcile_navigation_identity()
        directory = Path(plan["directory"])
        base = self._compose_base(directory, plan["file"], {
            "project_name": plan.get("compose_project_name", ""), "directory": plan["directory"],
            "containers": [{"config_files": ",".join(str(Path(plan["directory"]) / name) for name in plan.get("files", []))}],
        })
        if operation == "up":
            command = base + ["up", "-d", "--no-build"]
            if request.get("pull") is True:
                command += ["--pull", "always"]
        elif operation == "restart":
            command = base + ["restart", "--timeout", str(timeout)]
        else:
            # Deliberately omit --volumes/-v, --rmi, and --remove-orphans.
            command = base + ["down", "--timeout", str(timeout)]
        await progress({"phase": "starting", "percent": 15, "operation": f"compose.{operation}"})
        try:
            result = await asyncio.to_thread(
                self._run_cli, command, directory, timeout=timeout, capture=False,
            )
        except ComposeOperationError:
            raise
        if result.returncode != 0:
            raise ComposeOperationError(
                "compose_command_failed",
                f"Docker Compose {operation} failed; command output was suppressed to protect environment values",
                502,
                exit_code=int(result.returncode),
            )
        identity_after = {"status": "not_applicable"}
        if operation == "up":
            identity_after = await self._reconcile_navigation_identity()
        await progress({"phase": "completed", "percent": 100, "operation": f"compose.{operation}"})
        return {
            "project_id": project_id,
            "project_name": plan["project_name"],
            "operation": operation,
            "file": plan["file"],
            "services": plan["services"],
            "containers_before_count": plan["container_count"],
            "volumes_removed": False,
            "project_files_modified": False,
            "exit_code": 0,
            "navigation_identity": ({"before": identity_before, "after": identity_after} if operation == "up" else {"status": "not_applicable"}),
        }

    # T05.3 identity continuity hook
    def _navigation_identity_service(self):
        service = getattr(self, "_navigation_identity_service_instance", None)
        if service is None:
            from app.config import settings
            from app.services.navigation_identity import NavigationIdentityService
            from app.storage.navigation_identity_db import NavigationIdentityStore
            service = NavigationIdentityService(NavigationIdentityStore(settings.app_db), self.engine)
            self._navigation_identity_service_instance = service
        return service

    async def _reconcile_navigation_identity(self) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(self._navigation_identity_service().reconcile_engine_inventory)
        except Exception:
            # Compose already succeeded/failed independently; identity reconciliation is recoverable.
            return {"status": "pending", "reason": "identity_reconciliation_error", "bound": 0, "rebound": 0}

    async def _up(self, request: dict[str, Any], progress):
        return await self._execute("up", request, progress)

    async def _down(self, request: dict[str, Any], progress):
        return await self._execute("down", request, progress)

    async def _restart(self, request: dict[str, Any], progress):
        return await self._execute("restart", request, progress)
