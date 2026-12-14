from __future__ import annotations

import asyncio
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.services.compose_service_operations import (
    ComposeServiceOperations,
    MAX_SERVICE_LOG_BYTES,
)
from app.services.compose_operations import ComposeOperationError


COMPOSE_CONTENT = """services:
  database:
    image: postgres:16
  cache:
    image: redis:7
    depends_on:
      database:
        condition: service_started
  web:
    image: nginx:alpine
    depends_on:
      - cache
"""


class FakeEngine:
    enabled = True
    mutations_enabled = True
    socket_path = "/var/run/docker.sock"


class FakeEditor:
    def __init__(self, directory: Path):
        self.directory = directory

    def read_yaml(self, project_id, discovery, engine, filename):
        return {"content": COMPOSE_CONTENT, "file": filename}


class FakeProjectOperations:
    def __init__(self, directory: Path):
        self.engine = FakeEngine()
        self.discovery = object()
        self.editor = FakeEditor(directory)
        self.directory = directory
        self.cli_timeout = 20
        self.calls = []
        self.output = ""
        self.action_exit_code = 0
        self.logs_exit_code = 0
        self.project = {"project_id": "0123456789abcdefabcd", "project_name": "demo", "directory": str(directory)}
        self.containers = [
            {"ID": "db1234567890", "Name": "demo-database-1", "Service": "database", "State": "running"},
            {"ID": "cache123456789", "Name": "demo-cache-1", "Service": "cache", "State": "running"},
            {"ID": "web1234567890", "Name": "demo-web-1", "Service": "web", "State": "running"},
        ]
        self.protected = False

    def _require_engine(self, *, mutations):
        if not self.engine.enabled:
            raise ComposeOperationError("docker_engine_disabled", "disabled", 503)
        if mutations:
            if not self.engine.mutations_enabled:
                raise ComposeOperationError("docker_mutations_disabled", "disabled", 409)
            if os.environ.get("QNAP_COMPOSE_OPERATIONS_ENABLED", "false").lower() not in {"1", "true", "yes", "on"}:
                raise ComposeOperationError("compose_operations_disabled", "disabled", 409)

    def _cli_command(self):
        return ["/usr/bin/docker", "compose"]

    def _resolve_target(self, project_id, filename):
        if project_id != self.project["project_id"]:
            raise ComposeOperationError("compose_project_not_found", "not found", 404)
        selected = filename or "compose.yaml"
        if selected != "compose.yaml":
            raise ComposeOperationError("compose_file_not_found", "not found", 404)
        return self.project, self.directory / selected, selected

    def _compose_base(self, directory, filename, project=None):
        return self._cli_command() + ["-f", filename, "--project-directory", str(directory)]

    def _run_cli(self, args, directory, *, timeout, capture=True):
        self.calls.append(list(args))
        if "--quiet" in args:
            stdout = ""
        elif "--services" in args:
            stdout = "database\ncache\nweb\n"
        elif "ps" in args:
            stdout = json.dumps(self.containers)
        elif "logs" in args:
            stdout = self.output
        else:
            stdout = ""
        if "logs" in args:
            returncode = self.logs_exit_code
        elif any(token in args for token in ("start", "stop", "restart")):
            returncode = self.action_exit_code
        else:
            returncode = 0
        return subprocess.CompletedProcess(args, returncode, stdout=stdout, stderr="secret error")

    def _list_project_containers(self, directory, filename, project=None):
        safe = []
        for item in self.containers[:200]:
            safe.append({
                "id": item.get("ID", ""),
                "name": item.get("Name", ""),
                "service": item.get("Service", ""),
                "state": item.get("State", "unknown"),
                "health": item.get("Health"),
            })
        return safe, len(self.containers) > 200

    def _is_protected(self, project, containers):
        return self.protected


class FakeTasks:
    def __init__(self):
        self.handlers = {}

    def register_handler(self, name, handler):
        if name in self.handlers:
            raise ValueError("duplicate handler")
        self.handlers[name] = handler


class ComposeServiceOperationsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name) / "demo"
        self.directory.mkdir()
        (self.directory / "compose.yaml").write_text(COMPOSE_CONTENT, encoding="utf-8")
        self.project_ops = FakeProjectOperations(self.directory)
        self.service = ComposeServiceOperations(self.project_ops)
        self.env = patch.dict(os.environ, {"QNAP_COMPOSE_OPERATIONS_ENABLED": "true"}, clear=False)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_registers_three_service_task_handlers(self):
        tasks = FakeTasks()
        self.service.register(tasks)
        self.assertEqual(set(tasks.handlers), {
            "compose.service.start", "compose.service.stop", "compose.service.restart"
        })

    def test_service_inventory_contains_status_and_dependency_graph(self):
        result = self.service.list_services("0123456789abcdefabcd", "compose.yaml")
        by_name = {item["name"]: item for item in result["services"]}
        self.assertEqual(result["service_count"], 3)
        self.assertEqual(by_name["web"]["depends_on"], ["cache"])
        self.assertEqual(by_name["cache"]["depends_on"], ["database"])
        self.assertEqual(by_name["cache"]["required_by"], ["web"])
        self.assertEqual(by_name["web"]["status"], "running")

    def test_service_status_distinguishes_not_created_stopped_partial_running(self):
        self.assertEqual(self.service._service_state([]), "not_created")
        self.assertEqual(self.service._service_state([{"state": "exited"}]), "stopped")
        self.assertEqual(self.service._service_state([{"state": "running"}, {"state": "exited"}]), "partial")
        self.assertEqual(self.service._service_state([{"state": "running"}]), "running")

    def test_preview_is_scoped_to_one_service_and_warns_about_dependents(self):
        result = self.service.preview("0123456789abcdefabcd", "cache", "stop", "compose.yaml")
        self.assertEqual(result["service"], "cache")
        self.assertEqual(result["container_count"], 1)
        self.assertEqual(result["depends_on"], ["database"])
        self.assertEqual(result["required_by"], ["web"])
        self.assertTrue(result["confirmation_required"])
        self.assertTrue(result["effects"]["targets_only_selected_service"])
        self.assertFalse(result["effects"]["stops_dependents"])
        self.assertIn("Dependent services", result["warning"])

    def test_start_preview_does_not_require_confirmation(self):
        result = self.service.preview("0123456789abcdefabcd", "web", "start", "compose.yaml")
        self.assertFalse(result["confirmation_required"])

    def test_start_preview_warns_when_dependency_is_not_running(self):
        self.project_ops.containers = [item for item in self.project_ops.containers if item["Service"] != "cache"]
        result = self.service.preview("0123456789abcdefabcd", "web", "start", "compose.yaml")
        self.assertEqual(result["dependencies_not_running"], ["cache"])
        self.assertIn("will not start dependencies automatically", result["warning"])

    def test_invalid_service_name_rejected(self):
        with self.assertRaises(ComposeOperationError) as caught:
            self.service.preview("0123456789abcdefabcd", "--help", "stop", "compose.yaml")
        self.assertEqual(caught.exception.code, "invalid_service_name")

    def test_unknown_service_rejected(self):
        with self.assertRaises(ComposeOperationError) as caught:
            self.service.preview("0123456789abcdefabcd", "unknown", "stop", "compose.yaml")
        self.assertEqual(caught.exception.code, "compose_service_not_found")

    def test_invalid_operation_rejected(self):
        with self.assertRaises(ComposeOperationError) as caught:
            self.service.preview("0123456789abcdefabcd", "web", "down", "compose.yaml")
        self.assertEqual(caught.exception.code, "invalid_compose_service_operation")

    def test_service_without_existing_container_cannot_be_started_by_start_command(self):
        self.project_ops.containers = [item for item in self.project_ops.containers if item["Service"] != "web"]
        with self.assertRaises(ComposeOperationError) as caught:
            self.service.validate_target("0123456789abcdefabcd", "web", "start", "compose.yaml")
        self.assertEqual(caught.exception.code, "service_containers_not_found")

    def test_mutation_requires_compose_feature_flag(self):
        with patch.dict(os.environ, {"QNAP_COMPOSE_OPERATIONS_ENABLED": "false"}):
            with self.assertRaises(ComposeOperationError) as caught:
                self.service.validate_target("0123456789abcdefabcd", "web", "start", "compose.yaml")
        self.assertEqual(caught.exception.code, "compose_operations_disabled")

    def test_mutation_requires_docker_mutation_gate(self):
        self.project_ops.engine.mutations_enabled = False
        with self.assertRaises(ComposeOperationError) as caught:
            self.service.validate_target("0123456789abcdefabcd", "web", "start", "compose.yaml")
        self.assertEqual(caught.exception.code, "docker_mutations_disabled")

    def test_start_executes_only_selected_service(self):
        async def progress(_):
            return None
        result = asyncio.run(self.service._start({
            "project_id": "0123456789abcdefabcd", "service": "web", "file": "compose.yaml"
        }, progress))
        action = self.project_ops.calls[-1]
        self.assertEqual(action[-2:], ["start", "web"])
        self.assertNotIn("up", action)
        self.assertEqual(result["service"], "web")
        self.assertFalse(result["volumes_removed"])

    def test_stop_requires_confirmation_at_worker_boundary(self):
        async def progress(_):
            return None
        with self.assertRaises(ComposeOperationError) as caught:
            asyncio.run(self.service._stop({
                "project_id": "0123456789abcdefabcd", "service": "web", "file": "compose.yaml"
            }, progress))
        self.assertEqual(caught.exception.code, "confirmation_required")

    def test_stop_targets_only_selected_service_and_uses_timeout(self):
        async def progress(_):
            return None
        asyncio.run(self.service._stop({
            "project_id": "0123456789abcdefabcd", "service": "cache", "file": "compose.yaml",
            "timeout": 45, "confirm": True,
        }, progress))
        action = self.project_ops.calls[-1]
        self.assertEqual(action[-4:], ["stop", "--timeout", "45", "cache"])
        self.assertNotIn("--remove-orphans", action)
        self.assertNotIn("--volumes", action)

    def test_restart_requires_confirmation_at_worker_boundary(self):
        async def progress(_):
            return None
        with self.assertRaises(ComposeOperationError) as caught:
            asyncio.run(self.service._restart({
                "project_id": "0123456789abcdefabcd", "service": "web", "file": "compose.yaml"
            }, progress))
        self.assertEqual(caught.exception.code, "confirmation_required")

    def test_restart_targets_only_selected_service_and_does_not_recreate(self):
        async def progress(_):
            return None
        asyncio.run(self.service._restart({
            "project_id": "0123456789abcdefabcd", "service": "web", "file": "compose.yaml",
            "timeout": 33, "confirm": True,
        }, progress))
        action = self.project_ops.calls[-1]
        self.assertEqual(action[-4:], ["restart", "--timeout", "33", "web"])
        self.assertNotIn("up", action)
        self.assertNotIn("down", action)

    def test_protected_project_is_blocked_for_service_mutations(self):
        self.project_ops.protected = True
        async def progress(_):
            return None
        with self.assertRaises(ComposeOperationError) as caught:
            asyncio.run(self.service._start({
                "project_id": "0123456789abcdefabcd", "service": "web", "file": "compose.yaml"
            }, progress))
        self.assertEqual(caught.exception.code, "protected_compose_project")

    def test_failed_compose_command_returns_stable_error_without_stderr(self):
        self.project_ops.action_exit_code = 17
        async def progress(_):
            return None
        with self.assertRaises(ComposeOperationError) as caught:
            asyncio.run(self.service._start({
                "project_id": "0123456789abcdefabcd", "service": "web", "file": "compose.yaml"
            }, progress))
        self.assertEqual(caught.exception.code, "compose_service_command_failed")
        self.assertNotIn("secret error", caught.exception.message)

    def test_logs_include_tail_timestamps_and_redact_common_secrets(self):
        self.project_ops.output = (
            "2026-11-26T08:00:00Z INFO password=super-secret\n"
            "2026-11-26T08:00:01Z Authorization: Bearer abc.def.ghi\n"
            "2026-11-26T08:00:02Z https://user:pass@example.invalid/path\n"
        )
        result = self.service.logs("0123456789abcdefabcd", "web", "compose.yaml", tail=50, timestamps=True)
        action = self.project_ops.calls[-1]
        self.assertIn("logs", action)
        self.assertIn("--tail", action)
        self.assertIn("50", action)
        self.assertIn("--timestamps", action)
        self.assertEqual(action[-1], "web")
        self.assertNotIn("super-secret", result["logs"])
        self.assertNotIn("abc.def.ghi", result["logs"])
        self.assertNotIn("user:pass", result["logs"])
        self.assertEqual(result["redaction"], "best_effort_common_patterns")
        self.assertTrue(result["common_secret_patterns_redacted"])

    def test_logs_tail_is_bounded(self):
        result = self.service.logs("0123456789abcdefabcd", "web", "compose.yaml", tail=99999)
        self.assertEqual(result["tail"], 500)
        self.assertIn("500", self.project_ops.calls[-1])

    def test_logs_redact_quoted_values_with_spaces(self):
        self.project_ops.output = 'CONFIG password="two words secret" api_key=abc123\n'
        result = self.service.logs("0123456789abcdefabcd", "web", "compose.yaml")
        self.assertNotIn("two words secret", result["logs"])
        self.assertNotIn("abc123", result["logs"])

    def test_logs_response_is_bounded(self):
        self.project_ops.output = "x" * (MAX_SERVICE_LOG_BYTES + 1024)
        result = self.service.logs("0123456789abcdefabcd", "web", "compose.yaml")
        self.assertTrue(result["truncated"])
        self.assertLessEqual(len(result["logs"].encode("utf-8")), MAX_SERVICE_LOG_BYTES + 64)

    def test_logs_failure_does_not_expose_cli_stderr(self):
        self.project_ops.logs_exit_code = 1
        with self.assertRaises(ComposeOperationError) as caught:
            self.service.logs("0123456789abcdefabcd", "web", "compose.yaml")
        self.assertEqual(caught.exception.code, "compose_service_logs_failed")
        self.assertNotIn("secret error", caught.exception.message)

    def test_invalid_compose_configuration_blocks_service_inventory(self):
        original = self.project_ops._run_cli
        def fake(args, directory, *, timeout, capture=True):
            if "--quiet" in args:
                return subprocess.CompletedProcess(args, 1, stdout="", stderr="secret")
            return original(args, directory, timeout=timeout, capture=capture)
        self.project_ops._run_cli = fake
        with self.assertRaises(ComposeOperationError) as caught:
            self.service.list_services("0123456789abcdefabcd", "compose.yaml")
        self.assertEqual(caught.exception.code, "compose_config_invalid")


class ComposeServiceApiContractTests(unittest.TestCase):
    def test_service_routes_are_registered(self):
        from app.api.compose_services import router
        paths = {item.path: set(item.methods or set()) for item in router.routes}
        self.assertIn("GET", paths["/projects/{project_id}/services"])
        self.assertIn("GET", paths["/projects/{project_id}/services/{service_name}/operations/preview"])
        self.assertIn("POST", paths["/projects/{project_id}/services/{service_name}/start"])
        self.assertIn("POST", paths["/projects/{project_id}/services/{service_name}/stop"])
        self.assertIn("POST", paths["/projects/{project_id}/services/{service_name}/restart"])
        self.assertIn("GET", paths["/projects/{project_id}/services/{service_name}/logs"])

    def test_compose_router_can_mount_service_routes(self):
        from app.api.compose import router as compose_router
        from app.api.compose_services import router as service_router
        compose_router.include_router(service_router)
        paths = {item.path for item in compose_router.routes}
        self.assertIn("/api/compose/projects/{project_id}/services", paths)
        self.assertIn("/api/compose/projects/{project_id}/services/{service_name}/logs", paths)


if __name__ == "__main__":
    unittest.main()
