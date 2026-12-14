from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

import yaml

from app.services.compose_editor import (
    ComposeEditorError,
    DuplicateKeyLoader,
    validate_compose_yaml,
)
from app.services.compose_operations import (
    ComposeOperationError,
    ComposeProjectOperations,
    SERVICE_NAME_RE,
    _bounded_timeout,
)

MAX_SERVICE_LOG_TAIL = 500
MAX_SERVICE_LOG_BYTES = 256 * 1024
_SECRET_ASSIGNMENT_RE = re.compile(
    r"(?i)(\b(?:password|passwd|token|secret|api[_-]?key|access[_-]?key|authorization)\b\s*[:=]\s*)(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)"
)
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*")
_URL_CREDENTIAL_RE = re.compile(r"(://[^:/\s]+:)[^@/\s]+(@)")


def _safe_service_name(value: Any) -> str:
    name = str(value or "")
    if not SERVICE_NAME_RE.fullmatch(name):
        raise ComposeOperationError("invalid_service_name", "Invalid Compose service name", 422)
    return name


def _normalize_depends_on(value: Any) -> list[str]:
    if isinstance(value, list):
        candidates = value
    elif isinstance(value, dict):
        candidates = list(value.keys())
    else:
        candidates = []
    result: list[str] = []
    for item in candidates:
        if isinstance(item, str) and SERVICE_NAME_RE.fullmatch(item) and item not in result:
            result.append(item)
    return sorted(result, key=str.casefold)


def _redact_log_text(value: str) -> str:
    value = _BEARER_RE.sub("Bearer [REDACTED]", value)
    value = _URL_CREDENTIAL_RE.sub(r"\1[REDACTED]\2", value)
    return _SECRET_ASSIGNMENT_RE.sub(r"\1[REDACTED]", value)


def _bounded_log_text(value: str) -> tuple[str, bool]:
    encoded = value.encode("utf-8", errors="replace")
    if len(encoded) <= MAX_SERVICE_LOG_BYTES:
        return value, False
    clipped = encoded[-MAX_SERVICE_LOG_BYTES:]
    text = clipped.decode("utf-8", errors="replace")
    return "[Earlier log output truncated]\n" + text, True


class ComposeServiceOperations:
    """Service-scoped Compose operations built on the T04.3 safety boundary.

    All service mutations are queued. Commands target exactly one validated
    service name and never invoke `up`, `down`, `--remove-orphans`, volume
    deletion, image deletion, or project-file changes.
    """

    def __init__(self, project_operations: ComposeProjectOperations) -> None:
        self.project_operations = project_operations
        self.engine = project_operations.engine
        self.discovery = project_operations.discovery
        self.editor = project_operations.editor

    @classmethod
    def from_environment(cls, project_operations: ComposeProjectOperations) -> "ComposeServiceOperations":
        return cls(project_operations)

    def register(self, tasks: Any) -> None:
        tasks.register_handler("compose.service.start", self._start)
        tasks.register_handler("compose.service.stop", self._stop)
        tasks.register_handler("compose.service.restart", self._restart)

    def _require_engine(self, *, mutations: bool) -> None:
        self.project_operations._require_engine(mutations=mutations)
        self.project_operations._cli_command()

    def _load_project(self, project_id: str, filename: str | None) -> tuple[dict[str, Any], Path, str, dict[str, Any], dict[str, list[str]]]:
        self._require_engine(mutations=False)
        project, path, selected = self.project_operations._resolve_target(project_id, filename)
        try:
            read_result = self.editor.read_yaml(project_id, self.discovery, self.engine, selected)
            content = read_result.get("content", "")
            validate_compose_yaml(content)
            document = yaml.load(content, Loader=DuplicateKeyLoader)
        except ComposeEditorError as exc:
            raise ComposeOperationError(exc.code, exc.message, exc.status_code, **exc.details) from exc
        except yaml.YAMLError as exc:
            raise ComposeOperationError("invalid_compose_yaml", "Compose YAML could not be parsed", 422) from exc
        if not isinstance(document, dict) or not isinstance(document.get("services"), dict):
            raise ComposeOperationError("services_required", "Compose document has no services", 422)

        directory = path.parent
        base = self.project_operations._compose_base(directory, selected, project)
        config = self.project_operations._run_cli(
            base + ["config", "--quiet"], directory, timeout=self.project_operations.cli_timeout
        )
        if config.returncode != 0:
            raise ComposeOperationError("compose_config_invalid", "Docker Compose configuration validation failed", 422)
        service_result = self.project_operations._run_cli(
            base + ["config", "--services"], directory, timeout=self.project_operations.cli_timeout
        )
        if service_result.returncode != 0:
            raise ComposeOperationError("compose_services_unavailable", "Compose service inventory could not be read", 502)

        service_names = [line.strip() for line in (service_result.stdout or "").splitlines() if line.strip()]
        service_names = [name for name in service_names if SERVICE_NAME_RE.fullmatch(name)]
        if not service_names:
            raise ComposeOperationError("compose_services_unavailable", "Compose service inventory is empty or invalid", 422)

        definitions = document["services"]
        dependencies: dict[str, list[str]] = {}
        for service_name in service_names:
            definition = definitions.get(service_name, {})
            if not isinstance(definition, dict):
                definition = {}
            dependencies[service_name] = _normalize_depends_on(definition.get("depends_on"))
        # Only expose dependencies that Compose itself reports as valid services.
        known = set(service_names)
        dependencies = {
            service: [dependency for dependency in values if dependency in known]
            for service, values in dependencies.items()
        }
        return project, path, selected, {"names": service_names}, dependencies

    @staticmethod
    def _service_state(containers: list[dict[str, Any]]) -> str:
        if not containers:
            return "not_created"
        states = {str(item.get("state", "unknown")).lower() for item in containers}
        if states == {"running"}:
            return "running"
        if states.issubset({"exited", "stopped", "dead", "created"}):
            return "stopped"
        if "running" in states:
            return "partial"
        return "unknown"

    def list_services(self, project_id: str, filename: str | None = None) -> dict[str, Any]:
        project, path, selected, inventory, dependencies = self._load_project(project_id, filename)
        containers, truncated = self.project_operations._list_project_containers(path.parent, selected, project)
        dependents: dict[str, list[str]] = {name: [] for name in inventory["names"]}
        for service_name, required in dependencies.items():
            for dependency in required:
                dependents.setdefault(dependency, []).append(service_name)
        services = []
        for service_name in inventory["names"]:
            matched = [item for item in containers if item["service"] == service_name]
            services.append({
                "name": service_name,
                "status": self._service_state(matched),
                "container_count": len(matched),
                "running_count": sum(1 for item in matched if item["state"] == "running"),
                "containers": matched,
                "depends_on": dependencies.get(service_name, []),
                "required_by": sorted(dependents.get(service_name, []), key=str.casefold),
            })
        return {
            "project_id": project_id,
            "project_name": str(project.get("project_name", ""))[:128],
            "file": selected,
            "services": services,
            "service_count": len(services),
            "container_inventory_truncated": truncated,
            "protected_project": self.project_operations._is_protected(project, containers),
        }

    def preview(self, project_id: str, service_name: str, operation: str, filename: str | None = None) -> dict[str, Any]:
        if operation not in {"start", "stop", "restart"}:
            raise ComposeOperationError("invalid_compose_service_operation", "Service operation must be start, stop, or restart", 422)
        service_name = _safe_service_name(service_name)
        project, path, selected, inventory, dependencies = self._load_project(project_id, filename)
        if service_name not in inventory["names"]:
            raise ComposeOperationError("compose_service_not_found", "Service was not found in the selected Compose project", 404)
        containers, truncated = self.project_operations._list_project_containers(path.parent, selected, project)
        matched = [item for item in containers if item["service"] == service_name]
        if not matched:
            current_state = "not_created"
        else:
            current_state = self._service_state(matched)
        dependents = sorted(
            [name for name, required in dependencies.items() if service_name in required],
            key=str.casefold,
        )
        dependency_states = {
            dependency: self._service_state([item for item in containers if item["service"] == dependency])
            for dependency in dependencies.get(service_name, [])
        }
        dependencies_not_running = sorted(
            [name for name, state in dependency_states.items() if state != "running"],
            key=str.casefold,
        )
        warnings: list[str] = []
        if dependents and operation in {"stop", "restart"}:
            warnings.append("Dependent services will not be stopped or restarted automatically.")
        if dependencies_not_running and operation in {"start", "restart"}:
            warnings.append("One or more dependencies are not running; this operation will not start dependencies automatically.")
        return {
            "project_id": project_id,
            "project_name": str(project.get("project_name", ""))[:128],
            "file": selected,
            "service": service_name,
            "operation": operation,
            "current_status": current_state,
            "containers": matched,
            "container_count": len(matched),
            "container_inventory_truncated": truncated,
            "protected_project": self.project_operations._is_protected(project, containers),
            "operation_allowed": not self.project_operations._is_protected(project, containers),
            "depends_on": dependencies.get(service_name, []),
            "dependency_states": dependency_states,
            "dependencies_not_running": dependencies_not_running,
            "required_by": dependents,
            "confirmation_required": operation in {"stop", "restart"},
            "effects": {
                "targets_only_selected_service": True,
                "starts_dependencies": False,
                "stops_dependents": False,
                "recreates_containers": False,
                "modifies_compose_files": False,
                "removes_volumes": False,
                "removes_images": False,
            },
            "warnings": warnings,
            "warning": " ".join(warnings) if warnings else None,
        }

    def validate_target(self, project_id: str, service_name: str, operation: str, filename: str | None = None) -> dict[str, Any]:
        self._require_engine(mutations=True)
        plan = self.preview(project_id, service_name, operation, filename)
        if plan.get("protected_project"):
            raise ComposeOperationError(
                "protected_compose_project",
                "This Compose project contains or identifies the monitoring application and cannot be managed from itself",
                409,
            )
        if plan["container_count"] < 1:
            raise ComposeOperationError(
                "service_containers_not_found",
                "This service has no existing containers. Use project Up to create containers before service-level start/stop/restart.",
                409,
            )
        return plan

    async def _execute(self, operation: str, request: dict[str, Any], progress) -> dict[str, Any]:
        self._require_engine(mutations=True)
        project_id = str(request.get("project_id", ""))
        service_name = _safe_service_name(request.get("service", ""))
        filename = request.get("file")
        timeout = _bounded_timeout(request.get("timeout", 120))
        if operation in {"stop", "restart"} and request.get("confirm") is not True:
            raise ComposeOperationError("confirmation_required", f"Compose service {operation} requires explicit confirm=true", 400)

        plan = await asyncio.to_thread(self.validate_target, project_id, service_name, operation, filename)
        # Re-resolve the project directory from the approved Compose root. Never
        # trust a task payload path supplied by a caller.
        project, compose_path, selected = self.project_operations._resolve_target(project_id, filename)
        directory = compose_path.parent
        all_containers, _truncated = self.project_operations._list_project_containers(directory, selected, project)
        if self.project_operations._is_protected(project, all_containers):
            raise ComposeOperationError(
                "protected_compose_project",
                "This Compose project contains or identifies the monitoring application and cannot be managed from itself",
                409,
            )
        base = self.project_operations._compose_base(directory, selected, project)
        if operation == "start":
            command = base + ["start", service_name]
        elif operation == "stop":
            command = base + ["stop", "--timeout", str(timeout), service_name]
        else:
            command = base + ["restart", "--timeout", str(timeout), service_name]

        await progress({"phase": "starting", "percent": 15, "operation": f"compose.service.{operation}", "service": service_name})
        result = await asyncio.to_thread(
            self.project_operations._run_cli,
            command,
            directory,
            timeout=timeout,
            capture=False,
        )
        if result.returncode != 0:
            raise ComposeOperationError(
                "compose_service_command_failed",
                f"Docker Compose service {operation} failed; command output was suppressed to protect environment values",
                502,
                exit_code=int(result.returncode),
            )
        await progress({"phase": "completed", "percent": 100, "operation": f"compose.service.{operation}", "service": service_name})
        return {
            "project_id": project_id,
            "project_name": plan["project_name"],
            "service": service_name,
            "operation": operation,
            "file": selected,
            "containers_affected": plan["container_count"],
            "volumes_removed": False,
            "images_removed": False,
            "project_files_modified": False,
            "exit_code": 0,
        }

    async def _start(self, request: dict[str, Any], progress):
        return await self._execute("start", request, progress)

    async def _stop(self, request: dict[str, Any], progress):
        return await self._execute("stop", request, progress)

    async def _restart(self, request: dict[str, Any], progress):
        return await self._execute("restart", request, progress)

    def logs(
        self,
        project_id: str,
        service_name: str,
        filename: str | None = None,
        *,
        tail: int = 200,
        timestamps: bool = True,
    ) -> dict[str, Any]:
        self._require_engine(mutations=False)
        service_name = _safe_service_name(service_name)
        project, path, selected, inventory, _dependencies = self._load_project(project_id, filename)
        if service_name not in inventory["names"]:
            raise ComposeOperationError("compose_service_not_found", "Service was not found in the selected Compose project", 404)
        try:
            bounded_tail = max(1, min(int(tail), MAX_SERVICE_LOG_TAIL))
        except (TypeError, ValueError):
            bounded_tail = 200
        base = self.project_operations._compose_base(path.parent, selected, project)
        command = base + ["logs", "--no-color", "--tail", str(bounded_tail)]
        if timestamps:
            command.append("--timestamps")
        command.append(service_name)
        result = self.project_operations._run_cli(
            command, path.parent, timeout=self.project_operations.cli_timeout, capture=True
        )
        if result.returncode != 0:
            raise ComposeOperationError("compose_service_logs_failed", "Compose service logs could not be read", 502)
        raw = result.stdout or ""
        safe, truncated = _bounded_log_text(_redact_log_text(raw))
        return {
            "project_id": project_id,
            "project_name": str(project.get("project_name", ""))[:128],
            "service": service_name,
            "file": selected,
            "tail": bounded_tail,
            "timestamps": bool(timestamps),
            "logs": safe,
            "line_count": len(safe.splitlines()),
            "truncated": truncated,
            "redaction": "best_effort_common_patterns",
            "common_secret_patterns_redacted": True,
        }
