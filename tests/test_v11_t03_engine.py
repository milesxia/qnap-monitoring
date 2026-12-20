from __future__ import annotations

import json
import os
import socketserver
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from unittest.mock import patch

from app.services.docker_engine import DockerEngineClient, DockerEngineError, MAX_LIST_LIMIT


class _UnixServer(socketserver.UnixStreamServer):
    allow_reuse_address = True

    def __init__(self, address, handler):
        self.api_version = "1.44"
        self.http_status = 200
        self.response_override = None
        self.requests = []
        super().__init__(address, handler)


class _DockerHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        return

    def _send(self, body: bytes, content_type: str = "application/json"):
        self.send_response(self.server.http_status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.server.requests.append(self.path)
        if self.server.response_override is not None:
            self._send(self.server.response_override)
            return
        if self.path == "/_ping":
            self._send(b"OK", "text/plain")
            return
        if self.path == "/version":
            body = {
                "Version": "27.5.1", "ApiVersion": self.server.api_version,
                "MinAPIVersion": "1.24", "Os": "linux", "Arch": "amd64",
                "GitCommit": "abc123", "GoVersion": "go1.23",
            }
            self._send(json.dumps(body).encode())
            return
        if self.path.startswith("/v1.44/containers/json"):
            items = [{
                "Id": "container-1234567890", "Names": ["/demo-web"],
                "Image": "nginx:stable", "ImageID": "sha256:abc", "Command": "nginx -g daemon off",
                "Created": 1700000000, "State": "running", "Status": "Up 2 hours",
                "Ports": [{"PrivatePort": 80, "PublicPort": 8080, "Type": "tcp", "IP": "0.0.0.0"}],
                "Labels": {"homepage.group": "Web", "api_token": "do-not-return", "com.docker.compose.project": "demo"},
            }]
            self._send(json.dumps(items).encode())
            return
        if self.path.startswith("/v1.44/images/json"):
            self._send(json.dumps([{"Id": "sha256:image", "RepoTags": ["nginx:stable"], "Created": 1700000000, "Size": 12345, "Containers": 1}]).encode())
            return
        if self.path == "/v1.44/networks":
            self._send(json.dumps([{"Id": "network-1", "Name": "bridge", "Driver": "bridge", "Scope": "local", "Internal": False, "Attachable": False, "Containers": {"a": {}}}]).encode())
            return
        if self.path == "/v1.44/volumes":
            self._send(json.dumps({"Volumes": [{"Name": "app-data", "Driver": "local", "Scope": "local", "CreatedAt": "2026-11-25T00:00:00Z", "Mountpoint": "/var/lib/docker/volumes/app-data", "Labels": {"owner": "demo"}, "Options": None}]}).encode())
            return
        self.send_error(404)


class DockerEngineTransportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.socket_path = str(Path(self.temp.name) / "docker.sock")
        self.server = _UnixServer(self.socket_path, _DockerHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.client = DockerEngineClient(self.socket_path, timeout=1.0)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temp.cleanup()

    def test_probe_negotiates_api_version_and_reports_engine(self):
        result = self.client.probe()
        self.assertTrue(result["connected"])
        self.assertEqual(result["api_version"], "1.44")
        self.assertEqual(result["engine_version"], "27.5.1")
        self.assertTrue(result["read_only_client"])

    def test_container_list_is_bounded_and_sensitive_labels_are_redacted(self):
        result = self.client.list_containers(10)
        self.assertEqual(result["count"], 1)
        item = result["items"][0]
        self.assertEqual(item["names"], ["demo-web"])
        self.assertEqual(item["labels"]["api_token"], "[REDACTED]")
        self.assertNotIn("IP", item["ports"][0])
        self.assertTrue(any(path.startswith("/v1.44/containers/json") for path in self.server.requests))

    def test_image_network_and_volume_lists_are_normalized(self):
        self.assertEqual(self.client.list_images()["items"][0]["tags"], ["nginx:stable"])
        self.assertEqual(self.client.list_networks()["items"][0]["container_count"], 1)
        volume = self.client.list_volumes()["items"][0]
        self.assertEqual(volume["name"], "app-data")
        self.assertNotIn("mountpoint", volume)

    def test_requested_limit_is_clamped(self):
        result = self.client.list_containers(999999)
        self.assertEqual(result["limit"], MAX_LIST_LIMIT)

    def test_missing_socket_returns_disconnected_status_without_crashing(self):
        client = DockerEngineClient(str(Path(self.temp.name) / "missing.sock"))
        result = client.probe()
        self.assertFalse(result["connected"])
        self.assertEqual(result["error"]["code"], "socket_not_found")

    def test_tcp_endpoint_is_rejected(self):
        with self.assertRaises(ValueError):
            DockerEngineClient("tcp://127.0.0.1:2375")

    def test_invalid_environment_path_does_not_break_startup(self):
        with patch.dict(os.environ, {"QNAP_DOCKER_ENABLED": "true", "QNAP_DOCKER_SOCKET_PATH": "tcp://127.0.0.1:2375"}):
            client = DockerEngineClient.from_environment()
        self.assertFalse(client.configuration_status()["configured"])
        self.assertEqual(client.probe()["error"]["code"], "invalid_configuration")

    def test_unsupported_api_version_is_rejected(self):
        self.server.api_version = "1.20"
        result = self.client.probe()
        self.assertFalse(result["connected"])
        self.assertEqual(result["error"]["code"], "unsupported_api_version")

    def test_http_error_does_not_leak_daemon_body(self):
        self.server.http_status = 500
        with self.assertRaises(DockerEngineError) as caught:
            self.client.version()
        self.assertEqual(caught.exception.code, "daemon_http_error")
        self.assertNotIn("Internal Server Error", str(caught.exception))

    def test_oversized_response_is_rejected(self):
        self.server.response_override = b"x" * (4 * 1024 * 1024 + 1)
        with self.assertRaises(DockerEngineError) as caught:
            self.client.version()
        self.assertEqual(caught.exception.code, "response_too_large")

    def test_registry_health_does_not_attempt_network_connection(self):
        client = DockerEngineClient(str(Path(self.temp.name) / "not-mounted.sock"))
        result = client.start()
        self.assertFalse(result["socket_available"])
        self.assertFalse(result["connected"])


class DockerEngineRouteContractTests(unittest.TestCase):
    def test_read_only_routes_are_registered_and_authenticated(self):
        root = Path(__file__).resolve().parents[1]
        api_path = root / "app" / "api" / "docker.py"
        if api_path.is_file():
            source = api_path.read_text(encoding="utf-8")
        else:
            patch_path = root / "apply_v11_t03_engine.py"
            patch_source = patch_path.read_text(encoding="utf-8")
            source = patch_source.split("ROUTES = , 1)[1].split(", 1)[0]
        for route in ("/engine/status", "/engine/version", "/containers", "/images", "/networks", "/volumes"):
            self.assertIn(f'@router.get("{route}")', source)
        self.assertGreaterEqual(source.count("Depends(current_user)"), 6)
        self.assertIn("DockerEngineError", source)

    def test_client_exposes_only_the_approved_container_lifecycle_methods(self):
        # Deleting (volumes kept) and renaming arrived with 11.0.0-alpha.5 for the
        # container workbench and Compose takeover; kill, pause and exec remain absent.
        for method in ("start_container", "stop_container", "restart_container", "remove_container", "rename_container"):
            self.assertTrue(hasattr(DockerEngineClient, method))
        for method in ("kill_container", "pause_container", "delete_volume", "exec"):
            self.assertFalse(hasattr(DockerEngineClient, method))
        self.assertTrue(hasattr(DockerEngineClient, "pull_image"))
        self.assertTrue(hasattr(DockerEngineClient, "remove_image"))


if __name__ == "__main__":
    unittest.main()
