from __future__ import annotations

import asyncio
import json
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.services.compose_log_stream import (
    ALLOWED_SINCE,
    MAX_STREAM_BYTES,
    ComposeLogStreamOperations,
)
from app.services.compose_operations import ComposeOperationError


class FakeStdout:
    def __init__(self, chunks):
        self.chunks = list(chunks)

    async def read(self, _size):
        await asyncio.sleep(0)
        return self.chunks.pop(0) if self.chunks else b""


class FakeProcess:
    def __init__(self, chunks, returncode=0):
        self.stdout = FakeStdout(chunks)
        self.returncode = None
        self.final_returncode = returncode
        self.terminated = False
        self.killed = False

    def terminate(self):
        self.terminated = True
        self.returncode = -15

    def kill(self):
        self.killed = True
        self.returncode = -9

    async def wait(self):
        await asyncio.sleep(0)
        if self.returncode is None:
            self.returncode = self.final_returncode
        return self.returncode


class FakeProjectOperations:
    def __init__(self):
        self.command = ["docker", "compose"]
        self.directory = Path("/share/Container/demo")

    def _resolve_target(self, project_id, filename):
        return ({"project_name": "demo", "directory": str(self.directory)}, self.directory / filename, filename)

    def _compose_base(self, directory, filename, project=None):
        return self.command + ["-f", filename, "--project-directory", str(directory)]

    def _docker_environment(self):
        return {"PATH": "/usr/bin", "DOCKER_HOST": "unix:///var/run/docker.sock"}


class FakeComposeService:
    def __init__(self):
        self.project_operations = FakeProjectOperations()
        self.project_operations._resolve_target = self.project_operations._resolve_target

    def _load_project(self, project_id, filename):
        path = self.project_operations.directory / (filename or "compose.yaml")
        project = {"project_name": "demo", "directory": str(self.project_operations.directory)}
        return project, path, filename or "compose.yaml", {"names": ["web", "worker"]}, {}


class ComposeLogStreamPrepareTests(unittest.TestCase):
    def setUp(self):
        self.service = ComposeLogStreamOperations(FakeComposeService())

    def test_prepare_builds_follow_command_for_exact_service(self):
        spec = self.service.prepare("0123456789abcdefabcd", "web", "compose.yaml", tail=80, since="15m")
        self.assertIn("--follow", spec.command)
        self.assertIn("--tail", spec.command)
        self.assertIn("80", spec.command)
        self.assertIn("--since", spec.command)
        self.assertIn("15m", spec.command)
        self.assertEqual(spec.command[-1], "web")
        self.assertEqual(spec.environment["DOCKER_HOST"], "unix:///var/run/docker.sock")

    def test_tail_is_bounded(self):
        spec = self.service.prepare("0123456789abcdefabcd", "web", tail=9999)
        self.assertEqual(spec.tail, 500)

    def test_duration_is_bounded(self):
        spec = self.service.prepare("0123456789abcdefabcd", "web", duration_seconds=9999)
        self.assertEqual(spec.duration_seconds, 300)

    def test_only_allowlisted_since_values_are_accepted(self):
        self.assertEqual(ALLOWED_SINCE, {"1m", "5m", "15m", "1h", "6h", "24h", "7d"})
        with self.assertRaises(ComposeOperationError) as caught:
            self.service.prepare("0123456789abcdefabcd", "web", since="; touch /tmp/x")
        self.assertEqual(caught.exception.code, "invalid_log_since")

    def test_unknown_service_is_rejected(self):
        with self.assertRaises(ComposeOperationError) as caught:
            self.service.prepare("0123456789abcdefabcd", "unknown")
        self.assertEqual(caught.exception.code, "compose_service_not_found")

    def test_invalid_service_name_is_rejected(self):
        with self.assertRaises(ComposeOperationError):
            self.service.prepare("0123456789abcdefabcd", "web;id")


class ComposeLogStreamRuntimeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.service = ComposeLogStreamOperations(FakeComposeService())
        self.spec = self.service.prepare("0123456789abcdefabcd", "web", "compose.yaml")

    async def _collect(self, process, **kwargs):
        async def factory(*_args, **_kwargs):
            return process
        with patch("app.services.compose_log_stream.asyncio.create_subprocess_exec", new=factory):
            return [item async for item in self.service.stream(self.spec, **kwargs)]

    async def test_stream_emits_ready_log_and_done_events(self):
        process = FakeProcess([b"first line\nsecond line\n"])
        events = await self._collect(process)
        joined = "".join(events)
        self.assertIn("event: ready", joined)
        self.assertIn('"line":"first line"', joined)
        self.assertIn('"line":"second line"', joined)
        self.assertIn("event: done", joined)
        self.assertFalse(process.terminated)

    async def test_stream_redacts_common_secrets(self):
        process = FakeProcess([
            b"password=top-secret\n",
            b"Authorization: Bearer abc.def.ghi\n",
            b"https://user:pass@example.invalid/path\n",
        ])
        joined = "".join(await self._collect(process))
        self.assertNotIn("top-secret", joined)
        self.assertNotIn("abc.def.ghi", joined)
        self.assertNotIn("user:pass", joined)
        self.assertIn("[REDACTED]", joined)

    async def test_stream_suppresses_stderr_and_reports_nonzero_exit(self):
        process = FakeProcess([b"ok\n"], returncode=17)
        events = await self._collect(process)
        joined = "".join(events)
        self.assertIn("compose_service_log_stream_failed", joined)
        self.assertNotIn("secret error", joined)

    async def test_stream_obeys_byte_limit(self):
        process = FakeProcess([b"x" * (MAX_STREAM_BYTES + 32)])
        events = await self._collect(process)
        joined = "".join(events)
        self.assertIn('"reason":"byte_limit"', joined)
        self.assertTrue(process.terminated)

    async def test_stream_terminates_when_client_disconnects(self):
        process = FakeProcess([b"one\n", b"two\n"])
        async def disconnected():
            return True
        events = await self._collect(process, is_disconnected=disconnected)
        joined = "".join(events)
        self.assertIn('"reason":"client_disconnected"', joined)
        self.assertTrue(process.terminated)

    async def test_stream_cancellation_terminates_child_process(self):
        process = FakeProcess([b"line\n"])
        async def factory(*_args, **_kwargs):
            return process
        with patch("app.services.compose_log_stream.asyncio.create_subprocess_exec", new=factory):
            generator = self.service.stream(self.spec)
            await generator.__anext__()
            await generator.aclose()
        self.assertTrue(process.terminated)

    async def test_stream_reports_duration_limit(self):
        process = FakeProcess([])
        spec = self.service.prepare("0123456789abcdefabcd", "web", duration_seconds=1)
        async def factory(*_args, **_kwargs):
            return process
        async def no_data(_size):
            await asyncio.sleep(1.1)
            return b""
        process.stdout.read = no_data
        with patch("app.services.compose_log_stream.asyncio.create_subprocess_exec", new=factory):
            events = [item async for item in self.service.stream(spec)]
        self.assertIn('"reason":"duration_limit"', "".join(events))
        self.assertTrue(process.terminated)


class ComposeLogStreamApiTests(unittest.TestCase):
    def test_stream_route_is_registered(self):
        from app.api.compose_log_stream import router
        routes = {route.path: set(route.methods or set()) for route in router.routes}
        path = "/projects/{project_id}/services/{service_name}/logs/stream"
        self.assertIn("GET", routes[path])

    def test_stream_router_can_be_included(self):
        from fastapi import APIRouter
        from app.api.compose_log_stream import router
        root = APIRouter(prefix="/api/compose")
        root.include_router(router)
        paths = {route.path for route in root.routes}
        self.assertIn("/api/compose/projects/{project_id}/services/{service_name}/logs/stream", paths)


if __name__ == "__main__":
    unittest.main()
