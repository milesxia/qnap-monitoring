from __future__ import annotations

import asyncio
import json
import unittest
from pathlib import Path
from unittest.mock import patch
import yaml

from app.services.docker_engine import DockerEngineClient, DockerEngineError
from app.services.docker_image_ops import DockerImageOperations

IMAGE_ID = "sha256:" + "a" * 64
IMAGE_REF = "nginx:stable"


class DockerImageValidationTests(unittest.TestCase):
    def test_valid_image_references_are_accepted(self):
        for value in ("nginx", "nginx:stable", "library/nginx:1.27", "ghcr.io/acme/app:v1", "nginx@sha256:" + "b" * 64):
            self.assertEqual(DockerEngineClient.validate_image_reference(value), value)

    def test_invalid_image_references_are_rejected(self):
        for value in ("", "../etc/passwd", "http://example.com/image", "nginx?tag=latest", "UPPER/IMAGE", "nginx/../../x", "x" * 256):
            with self.subTest(value=value), self.assertRaises(DockerEngineError):
                DockerEngineClient.validate_image_reference(value)

    def test_image_tag_validation(self):
        self.assertEqual(DockerEngineClient.validate_image_tag("release_1.2"), "release_1.2")
        for value in ("../latest", "a/b", "", "x" * 129):
            if value == "":
                continue
            with self.subTest(value=value), self.assertRaises(DockerEngineError):
                DockerEngineClient.validate_image_tag(value)


class DockerImageEngineTests(unittest.TestCase):
    def setUp(self):
        self.client = DockerEngineClient("/tmp/docker.sock", enabled=True, mutations_enabled=True)

    def test_list_images_can_include_intermediate_images(self):
        with patch.object(self.client, "_request", return_value=[]) as request:
            self.client.list_images(25, all_images=True)
        self.assertEqual(request.call_args.args[0], "/images/json?all=1")

    def test_inspect_image_returns_safe_metadata_only(self):
        payload = {
            "Id": IMAGE_ID, "Parent": "", "RepoTags": [IMAGE_REF], "RepoDigests": ["nginx@sha256:" + "b" * 64],
            "Created": "2026-11-25T00:00:00Z", "Size": 1024, "VirtualSize": 2048,
            "Architecture": "amd64", "Os": "linux", "Author": "maintainer",
            "RootFS": {"Type": "layers", "Layers": ["sha256:x", "sha256:y"]},
            "Config": {"Labels": {"maintainer": "demo", "api_token": "secret"}, "Env": ["PASSWORD=secret"]},
        }
        with patch.object(self.client, "_request", return_value=payload):
            result = self.client.inspect_image(IMAGE_REF)
        self.assertEqual(result["id"], IMAGE_ID)
        self.assertEqual(result["size_bytes"], 1024)
        self.assertEqual(result["layer_count"], 2)
        self.assertEqual(result["labels"]["api_token"], "[REDACTED]")
        self.assertNotIn("PASSWORD=secret", json.dumps(result))

    def test_pull_image_parses_stream_and_emits_layer_progress(self):
        stream = b'\n'.join([
            json.dumps({"id": "layer1", "status": "Downloading", "progressDetail": {"current": 50, "total": 100}}).encode(),
            json.dumps({"id": "layer1", "status": "Download complete"}).encode(),
            json.dumps({"status": "Pull complete"}).encode(),
        ]) + b"\n"
        events = []
        def fake_request(path, **kwargs):
            self.assertTrue(path.startswith("/images/create?"))
            self.assertEqual(kwargs["method"], "POST")
            kwargs["on_chunk"](stream[:40])
            kwargs["on_chunk"](stream[40:])
            return b""
        with patch.object(self.client, "_request", side_effect=fake_request):
            result = self.client.pull_image(IMAGE_REF, on_progress=events.append)
        self.assertEqual(result["status"], "downloaded")
        self.assertEqual(result["layer_count"], 1)
        self.assertTrue(any(event.get("percent") == 50.0 for event in events))

    def test_pull_uses_real_unix_http_request_path_and_stream_reader(self):
        stream = json.dumps({"id": "layer", "status": "Pull complete"}).encode() + b"\n"
        captured = {}

        class FakeResponse:
            status = 200
            def __init__(self): self.sent = False
            def read(self, size=-1):
                if self.sent:
                    return b""
                self.sent = True
                return stream

        class FakeConnection:
            def __init__(self, _socket_path, timeout): captured["timeout"] = timeout
            def request(self, method, path, headers=None): captured.update(method=method, path=path)
            def getresponse(self): return FakeResponse()
            def close(self): pass

        self.client._api_version = "1.44"
        import time
        self.client._version_checked_at = time.monotonic()
        with patch("app.services.docker_engine._UnixHTTPConnection", FakeConnection), patch.object(self.client, "_socket_ready"):
            result = self.client.pull_image(IMAGE_REF)
        self.assertEqual(captured["method"], "POST")
        self.assertTrue(captured["path"].startswith("/v1.44/images/create?"))
        self.assertGreaterEqual(captured["timeout"], 120)
        self.assertEqual(result["status"], "downloaded")

    def test_pull_image_rejects_daemon_error_without_leaking_daemon_text(self):
        stream = json.dumps({"error": "private registry password invalid"}).encode() + b"\n"
        with patch.object(self.client, "_request", side_effect=lambda _path, **kwargs: (kwargs["on_chunk"](stream), b"")[1]):
            with self.assertRaises(DockerEngineError) as caught:
                self.client.pull_image(IMAGE_REF)
        self.assertEqual(caught.exception.code, "image_pull_failed")
        self.assertNotIn("password", caught.exception.public_message.lower())

    def test_pull_requires_mutation_opt_in(self):
        client = DockerEngineClient("/tmp/docker.sock", enabled=True, mutations_enabled=False)
        with patch.object(client, "_request") as request:
            with self.assertRaises(DockerEngineError) as caught:
                client.pull_image(IMAGE_REF)
        self.assertEqual(caught.exception.code, "docker_mutations_disabled")
        request.assert_not_called()

    def test_remove_image_refuses_when_any_container_uses_it(self):
        with patch.object(self.client, "inspect_image", return_value={"id": IMAGE_ID}), \
             patch.object(self.client, "list_images", return_value={"items": [{"id": IMAGE_ID, "containers": 2}], "truncated": False}), \
             patch.object(self.client, "_request") as request:
            with self.assertRaises(DockerEngineError) as caught:
                self.client.remove_image(IMAGE_REF)
        self.assertEqual(caught.exception.code, "image_in_use")
        request.assert_not_called()

    def test_remove_image_fails_closed_when_usage_count_is_unknown(self):
        with patch.object(self.client, "inspect_image", return_value={"id": IMAGE_ID}), \
             patch.object(self.client, "list_images", return_value={"items": [{"id": IMAGE_ID, "containers": None}], "truncated": False}), \
             patch.object(self.client, "_request") as request:
            with self.assertRaises(DockerEngineError) as caught:
                self.client.remove_image(IMAGE_REF)
        self.assertEqual(caught.exception.code, "image_usage_unknown")
        request.assert_not_called()

    def test_remove_image_uses_non_force_and_no_prune(self):
        with patch.object(self.client, "inspect_image", return_value={"id": IMAGE_ID}), \
             patch.object(self.client, "list_images", return_value={"items": [{"id": IMAGE_ID, "containers": 0}], "truncated": False}), \
             patch.object(self.client, "_request", return_value=[{"Untagged": IMAGE_REF}, {"Deleted": IMAGE_ID}]) as request:
            result = self.client.remove_image(IMAGE_REF)
        self.assertTrue(result["removed"])
        self.assertIn("force=0", request.call_args.args[0])
        self.assertIn("noprune=1", request.call_args.args[0])
        self.assertEqual(request.call_args.kwargs["method"], "DELETE")

    def test_arbitrary_delete_and_post_paths_are_rejected(self):
        with patch.object(self.client, "_socket_ready") as socket_ready:
            with self.assertRaises(DockerEngineError):
                self.client._request("/containers/x/delete", method="POST")
            with self.assertRaises(DockerEngineError):
                self.client._request("/volumes/important/prune", method="DELETE")
        socket_ready.assert_not_called()


class DockerImageOperationsTests(unittest.TestCase):
    def test_only_image_pull_and_remove_handlers_are_registered(self):
        class FakeTasks:
            def __init__(self): self.handlers = {}
            def register_handler(self, name, handler): self.handlers[name] = handler
        class FakeEngine:
            enabled = True
            mutations_enabled = True
            validate_image_reference = staticmethod(DockerEngineClient.validate_image_reference)
            validate_image_tag = staticmethod(DockerEngineClient.validate_image_tag)
            def pull_image(self, reference, tag, callback):
                callback({"phase": "pulling", "percent": 50})
                return {"reference": reference, "status": "downloaded"}
            def remove_image(self, reference): return {"reference": reference, "removed": True}
        tasks = FakeTasks()
        DockerImageOperations(FakeEngine()).register(tasks)
        self.assertEqual(set(tasks.handlers), {"image.pull", "image.remove"})

    def test_pull_handler_emits_progress_and_returns_result(self):
        class FakeEngine:
            enabled = True
            mutations_enabled = True
            validate_image_reference = staticmethod(DockerEngineClient.validate_image_reference)
            validate_image_tag = staticmethod(DockerEngineClient.validate_image_tag)
            def pull_image(self, reference, tag, callback):
                callback({"phase": "pulling", "percent": 40})
                return {"reference": reference, "status": "downloaded"}
        async def run():
            events = []
            async def progress(value): events.append(value)
            result = await DockerImageOperations(FakeEngine())._pull_handler({"reference": IMAGE_REF}, progress)
            self.assertEqual(result["status"], "downloaded")
            self.assertEqual(events[0]["phase"], "connecting")
            self.assertEqual(events[-1]["percent"], 100)
        asyncio.run(run())

    def test_image_operations_fail_closed_when_mutations_disabled(self):
        class FakeEngine:
            enabled = True
            mutations_enabled = False
            validate_image_reference = staticmethod(DockerEngineClient.validate_image_reference)
            validate_image_tag = staticmethod(DockerEngineClient.validate_image_tag)
        async def run():
            async def progress(_value): pass
            with self.assertRaises(DockerEngineError):
                await DockerImageOperations(FakeEngine())._remove_handler({"reference": IMAGE_REF}, progress)
        asyncio.run(run())


class DockerImageApiContractTests(unittest.TestCase):
    def test_image_routes_have_role_boundaries_and_confirmation(self):
        source = (Path(__file__).resolve().parents[1] / "app/api/docker.py").read_text(encoding="utf-8")
        self.assertIn('@router.post("/images/pull"', source)
        self.assertIn('user=Depends(require_role("operator"))', source)
        self.assertIn('@router.post("/images/remove"', source)
        self.assertIn('user=Depends(require_role("admin"))', source)
        self.assertIn('body.get("confirm") is not True', source)
        self.assertIn('@router.get("/images/detail")', source)

    def test_default_compose_turns_on_container_management(self):
        # V11 decision: container actions are on by default; the API still
        # limits them to operators (image removal to administrators).
        root = Path(__file__).resolve().parents[1]
        compose = yaml.safe_load((root / "docker-compose.yml").read_text(encoding="utf-8"))
        service = compose["services"]["qnap-monitoring"]
        self.assertEqual(service["environment"]["QNAP_DOCKER_ENABLED"], "true")
        self.assertEqual(service["environment"]["QNAP_DOCKER_MUTATIONS_ENABLED"], "true")
        self.assertIn("/var/run/docker.sock:/var/run/docker.sock", service["volumes"])

    def test_main_registers_image_task_handlers(self):
        source = (Path(__file__).resolve().parents[1] / "app/main.py").read_text(encoding="utf-8")
        self.assertIn("DockerImageOperations", source)
        self.assertIn("docker_image_operations.register(app.state.docker_tasks)", source)


if __name__ == "__main__":
    unittest.main()
