from __future__ import annotations

import asyncio
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.services.compose_operations import ComposeOperationError, ComposeProjectOperations


COMPOSE_CONTENT = "services:\n  web:\n    image: nginx:alpine\n  cache:\n    image: redis:7-alpine\n"


class FakeEngine:
    enabled = True
    mutations_enabled = True
    socket_path = "/var/run/docker.sock"


class FakeDiscovery:
    def __init__(self, project):
        self.project = project

    def discover(self, engine=None, force=False):
        return {"projects": [self.project]}


class FakeEditor:
    def __init__(self, directory: Path, project: dict, *, cli=True):
        self.directory = directory
        self.project = project
        self.cli = cli

    def _resolve_project(self, project_id, discovery, engine):
        if project_id != self.project["project_id"]:
            from app.services.compose_editor import ComposeEditorError
            raise ComposeEditorError("compose_project_not_found", "Not found", 404)
        return self.project

    def _compose_path(self, project, filename):
        selected = filename or "compose.yaml"
        if selected != "compose.yaml":
            from app.services.compose_editor import ComposeEditorError
            raise ComposeEditorError("compose_file_not_found", "Not found", 404)
        return self.directory / selected, selected

    def read_yaml(self, project_id, discovery, engine, filename):
        return {"content": COMPOSE_CONTENT, "file": filename}

    def _compose_cli_command(self):
        return ["/usr/bin/docker", "compose"] if self.cli else None


class FakeTasks:
    def __init__(self):
        self.handlers = {}

    def register_handler(self, task_type, handler):
        if task_type in self.handlers:
            raise ValueError("duplicate handler")
        self.handlers[task_type] = handler


class ComposeProjectOperationsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name) / "demo"
        self.directory.mkdir()
        (self.directory / "compose.yaml").write_text(COMPOSE_CONTENT, encoding="utf-8")
        self.project = {
            "project_id": "0123456789abcdefabcd",
            "project_name": "demo",
            "directory": str(self.directory),
            "compose_files": [{"name": "compose.yaml"}],
        }
        self.engine = FakeEngine()
        self.discovery = FakeDiscovery(self.project)
        self.editor = FakeEditor(self.directory, self.project)
        self.service = ComposeProjectOperations(self.engine, self.discovery, self.editor)
        self.env = patch.dict(os.environ, {"QNAP_COMPOSE_OPERATIONS_ENABLED": "true"}, clear=False)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def fake_cli(self, args, directory, *, timeout, capture=True):
        if "--services" in args:
            return subprocess.CompletedProcess(args, 0, stdout="web\ncache\n", stderr="")
        if "ps" in args:
            return subprocess.CompletedProcess(
                args, 0,
                stdout=json.dumps([
                    {"ID": "abc123456789", "Name": "demo-web-1", "Service": "web", "State": "running"},
                    {"ID": "def123456789", "Name": "demo-cache-1", "Service": "cache", "State": "running"},
                ]),
                stderr="",
            )
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    def test_registers_all_lifecycle_handlers(self):
        tasks = FakeTasks()
        self.service.register(tasks)
        self.assertEqual(set(tasks.handlers), {"compose.up", "compose.down", "compose.restart"})

    def test_preview_lists_services_and_containers_without_secret_values(self):
        with patch.object(self.service, "_run_cli", side_effect=self.fake_cli):
            result = self.service.preview(self.project["project_id"], "down", "compose.yaml")
        self.assertEqual(result["services"], ["web", "cache"])
        self.assertEqual(result["container_count"], 2)
        self.assertTrue(result["confirmation_required"])
        self.assertFalse(result["effects"]["removes_volumes"])
        self.assertFalse(result["effects"]["removes_images"])
        self.assertFalse(result["effects"]["modifies_compose_files"])

    def test_up_uses_no_build_and_does_not_remove_orphans(self):
        calls = []

        def fake(args, directory, *, timeout, capture=True):
            calls.append(list(args))
            return self.fake_cli(args, directory, timeout=timeout, capture=capture)

        async def progress(value):
            return None

        with patch.object(self.service, "_run_cli", side_effect=fake):
            result = asyncio.run(self.service._up({"project_id": self.project["project_id"], "file": "compose.yaml"}, progress))
        action = calls[-1]
        self.assertIn("up", action)
        self.assertIn("--no-build", action)
        self.assertNotIn("--remove-orphans", action)
        self.assertFalse(result["volumes_removed"])
        self.assertEqual(result["containers_before_count"], 2)

    def test_down_never_removes_volumes_images_or_orphans(self):
        calls = []

        def fake(args, directory, *, timeout, capture=True):
            calls.append(list(args))
            return self.fake_cli(args, directory, timeout=timeout, capture=capture)

        async def progress(value):
            return None

        with patch.object(self.service, "_run_cli", side_effect=fake):
            result = asyncio.run(self.service._down({"project_id": self.project["project_id"], "file": "compose.yaml", "confirm": True}, progress))
        action = calls[-1]
        self.assertIn("down", action)
        for forbidden in ("-v", "--volumes", "--rmi", "--remove-orphans"):
            self.assertNotIn(forbidden, action)
        self.assertFalse(result["volumes_removed"])
        self.assertFalse(result["project_files_modified"])

    def test_down_requires_confirmation_at_worker_boundary(self):
        async def progress(value):
            return None
        with self.assertRaises(ComposeOperationError) as caught:
            asyncio.run(self.service._down({"project_id": self.project["project_id"]}, progress))
        self.assertEqual(caught.exception.code, "confirmation_required")

    def test_protected_management_project_cannot_be_operated(self):
        self.project["project_name"] = "qnap-monitoring"
        async def progress(value):
            return None
        with patch.object(self.service, "_run_cli", side_effect=self.fake_cli):
            with self.assertRaises(ComposeOperationError) as caught:
                asyncio.run(self.service._up({"project_id": self.project["project_id"]}, progress))
        self.assertEqual(caught.exception.code, "protected_compose_project")

    def test_feature_flag_defaults_to_disabled(self):
        with patch.dict(os.environ, {"QNAP_COMPOSE_OPERATIONS_ENABLED": "false"}):
            with self.assertRaises(ComposeOperationError) as caught:
                self.service.validate_target(self.project["project_id"], "compose.yaml")
        self.assertEqual(caught.exception.code, "compose_operations_disabled")

    def test_docker_mutation_gate_is_required(self):
        self.engine.mutations_enabled = False
        with self.assertRaises(ComposeOperationError) as caught:
            self.service.validate_target(self.project["project_id"], "compose.yaml")
        self.assertEqual(caught.exception.code, "docker_mutations_disabled")

    def test_compose_cli_must_be_available(self):
        self.editor.cli = False
        with patch.object(self.service, "_run_cli", side_effect=self.fake_cli):
            with self.assertRaises(ComposeOperationError) as caught:
                self.service.preview(self.project["project_id"], "up", "compose.yaml")
        self.assertEqual(caught.exception.code, "compose_cli_unavailable")

    def test_enqueue_preflight_rejects_missing_compose_cli(self):
        self.editor.cli = False
        with self.assertRaises(ComposeOperationError) as caught:
            self.service.validate_target(self.project["project_id"], "compose.yaml")
        self.assertEqual(caught.exception.code, "compose_cli_unavailable")

    def test_invalid_compose_config_blocks_preview(self):
        def fake(args, directory, *, timeout, capture=True):
            if "config" in args and "--quiet" in args:
                return subprocess.CompletedProcess(args, 1, stdout="", stderr="SECRET_SHOULD_NOT_LEAK")
            return self.fake_cli(args, directory, timeout=timeout, capture=capture)
        with patch.object(self.service, "_run_cli", side_effect=fake):
            with self.assertRaises(ComposeOperationError) as caught:
                self.service.preview(self.project["project_id"], "up", "compose.yaml")
        self.assertEqual(caught.exception.code, "compose_config_invalid")
        self.assertNotIn("SECRET_SHOULD_NOT_LEAK", caught.exception.message)

    def test_compose_subprocess_environment_does_not_inherit_application_secrets_or_remote_context(self):
        with patch.dict(os.environ, {
            "QNAP_ADMIN_PASSWORD": "must-not-leak",
            "DOCKER_CONTEXT": "remote-production",
            "DOCKER_TLS_VERIFY": "1",
            "COMPOSE_FILE": "/tmp/other-compose.yml",
            "PATH": "/usr/bin",
            "HOME": "/home/test",
            "DOCKER_CONFIG": "/home/test/.docker",
        }, clear=True):
            env = self.service._docker_environment()
        self.assertEqual(env["DOCKER_HOST"], "unix:///var/run/docker.sock")
        self.assertEqual(env["PATH"], "/usr/bin")
        self.assertEqual(env["DOCKER_CONFIG"], "/home/test/.docker")
        self.assertNotIn("QNAP_ADMIN_PASSWORD", env)
        self.assertNotIn("DOCKER_CONTEXT", env)
        self.assertNotIn("DOCKER_TLS_VERIFY", env)
        self.assertNotIn("COMPOSE_FILE", env)

    def test_invalid_project_id_is_rejected(self):
        with self.assertRaises(ComposeOperationError) as caught:
            self.service.validate_target("../etc/passwd", "compose.yaml")
        self.assertEqual(caught.exception.code, "invalid_project_id")

    def test_restart_uses_timeout_and_does_not_recreate(self):
        calls = []
        def fake(args, directory, *, timeout, capture=True):
            calls.append(list(args))
            return self.fake_cli(args, directory, timeout=timeout, capture=capture)
        async def progress(value):
            return None
        with patch.object(self.service, "_run_cli", side_effect=fake):
            asyncio.run(self.service._restart({"project_id": self.project["project_id"], "timeout": 45}, progress))
        action = calls[-1]
        self.assertIn("restart", action)
        self.assertIn("45", action)
        self.assertNotIn("up", action)
        self.assertNotIn("down", action)


class ComposeOperationsApiContractTests(unittest.TestCase):
    def test_preview_and_lifecycle_routes_are_registered(self):
        from app.api.compose_operations import router
        methods_by_path = {}
        for item in router.routes:
            methods_by_path.setdefault(item.path, set()).update(item.methods or set())
        self.assertIn("GET", methods_by_path["/projects/{project_id}/operations/preview"])
        self.assertIn("POST", methods_by_path["/projects/{project_id}/up"])
        self.assertIn("POST", methods_by_path["/projects/{project_id}/down"])
        self.assertIn("POST", methods_by_path["/projects/{project_id}/restart"])

    def test_compose_router_can_mount_operations_routes(self):
        from app.api.compose import router as compose_router
        from app.api.compose_operations import router as operations_router
        compose_router.include_router(operations_router)
        paths = {item.path for item in compose_router.routes}
        self.assertIn("/api/compose/projects/{project_id}/up", paths)
        self.assertIn("/api/compose/projects/{project_id}/down", paths)
        self.assertIn("/api/compose/projects/{project_id}/restart", paths)


if __name__ == "__main__":
    unittest.main()
