from __future__ import annotations

import asyncio
import json
import os
import socketserver
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from unittest.mock import patch

from app.services.docker_engine import DockerEngineClient, DockerEngineError
from app.services.docker_container_ops import DockerContainerOperations
from app.services.docker_tasks import DockerTaskManager
from app.storage.docker_db import DockerDB

CONTAINER_ID = "a" * 64


class _UnixServer(socketserver.UnixStreamServer):
    allow_reuse_address = True

    def __init__(self, address, handler):
        self.api_version = "1.44"
        self.requests = []
        self.post_status = 204
        super().__init__(address, handler)


class _DockerHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        return

    def _send(self, status: int, body: bytes = b"", content_type: str = "application/json"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_GET(self):
        self.server.requests.append(("GET", self.path))
        if self.path == "/version":
            self._send(200, json.dumps({"Version": "27.5.1", "ApiVersion": self.server.api_version, "MinAPIVersion": "1.24", "Os": "linux", "Arch": "amd64"}).encode())
            return
        if self.path.startswith(f"/v1.44/containers/{CONTAINER_ID}/json"):
            detail = {
                "Id": CONTAINER_ID, "Name": "/web", "Created": "2026-11-25T00:00:00Z", "RestartCount": 2,
                "Config": {"Image": "nginx:stable", "Env": ["PORT=80", "DB_PASSWORD=secret"], "Labels": {"owner": "demo", "api_token": "secret"}},
                "State": {"Status": "running", "Running": True, "ExitCode": 0},
                "HostConfig": {"Privileged": False, "RestartPolicy": {"Name": "unless-stopped", "MaximumRetryCount": 0}},
                "Mounts": [{"Type": "bind", "Source": "/share/app", "Destination": "/data", "RW": True}],
                "NetworkSettings": {"Networks": {"bridge": {"IPAddress": "172.17.0.2"}}},
            }
            self._send(200, json.dumps(detail).encode())
            return
        self._send(404, b"not found", "text/plain")

    def do_POST(self):
        self.server.requests.append(("POST", self.path))
        self._send(self.server.post_status)


class DockerContainerLifecycleTransportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.socket_path = str(Path(self.temp.name) / "docker.sock")
        self.server = _UnixServer(self.socket_path, _DockerHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.client = DockerEngineClient(self.socket_path, timeout=1.0, enabled=True, mutations_enabled=True)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temp.cleanup()

    def test_start_stop_restart_use_only_allowlisted_post_paths(self):
        self.assertTrue(self.client.start_container(CONTAINER_ID)["changed"])
        self.assertTrue(self.client.stop_container(CONTAINER_ID)["changed"])
        self.assertTrue(self.client.restart_container(CONTAINER_ID)["changed"])
        actions = [path for method, path in self.server.requests if method == "POST"]
        self.assertEqual(actions, [
            f"/v1.44/containers/{CONTAINER_ID}/start",
            f"/v1.44/containers/{CONTAINER_ID}/stop",
            f"/v1.44/containers/{CONTAINER_ID}/restart",
        ])

    def test_304_is_reported_as_no_change(self):
        self.server.post_status = 304
        result = self.client.start_container(CONTAINER_ID)
        self.assertFalse(result["changed"])

    def test_mutations_are_disabled_by_default(self):
        client = DockerEngineClient(self.socket_path, enabled=True)
        with self.assertRaises(DockerEngineError) as caught:
            client.start_container(CONTAINER_ID)
        self.assertEqual(caught.exception.code, "docker_mutations_disabled")
        self.assertFalse(any(method == "POST" for method, _ in self.server.requests))

    def test_invalid_container_id_is_rejected_before_request(self):
        for value in ("../etc/passwd", "abc", "a" * 65, "http://localhost"):
            with self.subTest(value=value), self.assertRaises(DockerEngineError):
                self.client.stop_container(value)
        self.assertFalse(any(method == "POST" for method, _ in self.server.requests))

    def test_only_container_lifecycle_paths_are_allowed_for_post(self):
        with self.assertRaises(DockerEngineError) as caught:
            self.client._request(f"/containers/{CONTAINER_ID}/delete", method="POST", expect_json=False, accepted_statuses=(204,))
        self.assertEqual(caught.exception.code, "invalid_api_path")
        self.assertFalse(any(method == "POST" for method, _ in self.server.requests))

    def test_inspect_never_returns_environment_values_or_mountpoint_ip(self):
        result = self.client.inspect_container(CONTAINER_ID)
        self.assertEqual(result["name"], "web")
        self.assertEqual(result["environment_keys"], ["DB_PASSWORD", "PORT"])
        self.assertNotIn("secret", json.dumps(result))
        self.assertEqual(result["labels"]["api_token"], "[REDACTED]")
        self.assertNotIn("IPAddress", json.dumps(result))

    def test_environment_mutation_flag_requires_engine_opt_in(self):
        with patch.dict(os.environ, {
            "QNAP_DOCKER_ENABLED": "false",
            "QNAP_DOCKER_MUTATIONS_ENABLED": "true",
        }, clear=True):
            client = DockerEngineClient.from_environment()
        self.assertFalse(client.enabled)
        self.assertFalse(client.mutations_enabled)

    def test_mutation_flag_requires_both_engine_and_mutation_opt_in(self):
        with tempfile.TemporaryDirectory() as temp:
            socket_path = str(Path(temp) / "docker.sock")
            import socket
            listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            listener.bind(socket_path)
            try:
                with patch.dict(os.environ, {
                    "QNAP_DOCKER_ENABLED": "true",
                    "QNAP_DOCKER_MUTATIONS_ENABLED": "true",
                    "QNAP_DOCKER_SOCKET_PATH": socket_path,
                }, clear=True):
                    client = DockerEngineClient.from_environment()
                self.assertTrue(client.enabled)
                self.assertTrue(client.mutations_enabled)
            finally:
                listener.close()

    def test_unknown_mutation_flag_fails_closed(self):
        with patch.dict(os.environ, {
            "QNAP_DOCKER_ENABLED": "true",
            "QNAP_DOCKER_MUTATIONS_ENABLED": "maybe",
        }, clear=True):
            client = DockerEngineClient.from_environment()
        self.assertFalse(client.mutations_enabled)
        self.assertEqual(client.configuration_status()["state"], "invalid_configuration")


class DockerContainerOperationsTests(unittest.TestCase):
    def test_only_start_stop_restart_task_handlers_are_registered(self):
        class FakeTasks:
            def __init__(self):
                self.handlers = {}
            def register_handler(self, task_type, handler):
                if task_type in self.handlers:
                    raise ValueError("duplicate")
                self.handlers[task_type] = handler

        class FakeEngine:
            mutations_enabled = True
            @staticmethod
            def validate_container_id(value):
                if value != CONTAINER_ID:
                    raise DockerEngineError("invalid_container_id", "invalid")
                return value
            def start_container(self, value): return {"action": "start", "container_id": value}
            def stop_container(self, value): return {"action": "stop", "container_id": value}
            def restart_container(self, value): return {"action": "restart", "container_id": value}

        tasks = FakeTasks()
        DockerContainerOperations(FakeEngine()).register(tasks)
        self.assertEqual(set(tasks.handlers), {"container.start", "container.stop", "container.restart", "container.remove", "image.prune"})

        async def run():
            events = []
            async def progress(data): events.append(data)
            result = await tasks.handlers["container.start"]({"container_id": CONTAINER_ID}, progress)
            self.assertEqual(result["action"], "start")
            self.assertEqual(events[-1]["percent"], 100)
        asyncio.run(run())

    def test_registered_lifecycle_task_runs_through_persistent_queue(self):
        class FakeEngine:
            mutations_enabled = True
            calls = []
            @staticmethod
            def validate_container_id(value): return CONTAINER_ID
            def start_container(self, value):
                self.calls.append(("start", value))
                return {"action": "start", "container_id": value}
            def stop_container(self, value):
                self.calls.append(("stop", value))
                return {"action": "stop", "container_id": value}
            def restart_container(self, value):
                self.calls.append(("restart", value))
                return {"action": "restart", "container_id": value}

        async def run():
            with tempfile.TemporaryDirectory() as temp:
                database = Path(temp) / "app.db"
                DockerDB(database).initialize()
                tasks = DockerTaskManager(database, poll_interval=0.05)
                engine = FakeEngine()
                DockerContainerOperations(engine).register(tasks)
                await tasks.start()
                try:
                    task = await tasks.enqueue("container.start", {"container_id": CONTAINER_ID}, requested_by=7)
                    deadline = asyncio.get_running_loop().time() + 2.0
                    current = None
                    while asyncio.get_running_loop().time() < deadline:
                        current = tasks.get_task(task["id"])
                        if current and current["status"] in {"succeeded", "failed"}:
                            break
                        await asyncio.sleep(0.02)
                    self.assertEqual(current["status"], "succeeded")
                    self.assertEqual(current["result"]["action"], "start")
                    self.assertEqual(engine.calls, [("start", CONTAINER_ID)])
                finally:
                    await tasks.stop()
        asyncio.run(run())

    def test_handler_fails_closed_if_mutations_disabled(self):
        class FakeTasks:
            def __init__(self): self.handlers = {}
            def register_handler(self, task_type, handler): self.handlers[task_type] = handler
        class FakeEngine:
            mutations_enabled = False
            @staticmethod
            def validate_container_id(value): return CONTAINER_ID
        tasks = FakeTasks()
        DockerContainerOperations(FakeEngine()).register(tasks)
        async def run():
            async def progress(_data): pass
            with self.assertRaises(DockerEngineError):
                await tasks.handlers["container.stop"]({"container_id": CONTAINER_ID}, progress)
        asyncio.run(run())


class DockerContainerLifecycleApiContractTests(unittest.TestCase):
    def test_lifecycle_routes_require_operator_and_enqueue_tasks(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / "app/api/docker.py").read_text(encoding="utf-8")
        for action in ("start", "stop", "restart"):
            self.assertIn(f'@router.post("/containers/{{container_id}}/{action}"', source)
            self.assertIn(f'await tasks.enqueue("container.{action}"', source)
        self.assertGreaterEqual(source.count('Depends(require_role("operator"))'), 3)
        self.assertIn("docker_mutations_disabled", source)

    def test_default_compose_enables_container_actions_for_operators(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn('QNAP_DOCKER_MUTATIONS_ENABLED: "true"', source)
        self.assertIn("operators and administrators", source)

    def test_main_registers_handlers_before_lifespan_worker_starts(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / "app/main.py").read_text(encoding="utf-8")
        self.assertIn("DockerContainerOperations", source)
        self.assertIn("docker_container_operations.register(app.state.docker_tasks)", source)


if __name__ == "__main__":
    unittest.main()
