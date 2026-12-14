from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.services.docker_engine import DockerEngineClient, DockerEngineError


class DockerEngineOptInTests(unittest.TestCase):
    def test_environment_defaults_to_disabled(self):
        with patch.dict(os.environ, {}, clear=True):
            client = DockerEngineClient.from_environment()
        status = client.configuration_status()
        self.assertFalse(status["enabled"])
        self.assertFalse(status["socket_available"])
        self.assertEqual(status["state"], "disabled")
        self.assertFalse(client.probe()["connected"])

    def test_disabled_probe_does_not_touch_socket(self):
        with patch.dict(os.environ, {"QNAP_DOCKER_ENABLED": "false", "QNAP_DOCKER_SOCKET_PATH": "/path/that/must/not/be/read"}, clear=True):
            client = DockerEngineClient.from_environment()
        self.assertEqual(client.probe()["state"], "disabled")
        self.assertFalse(client.configuration_status()["socket_available"])

    def test_explicit_true_enables_socket_client(self):
        with tempfile.TemporaryDirectory() as temp:
            socket_path = str(Path(temp) / "docker.sock")
            # A Unix socket file is created by binding, but no daemon is required here.
            import socket
            listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            listener.bind(socket_path)
            try:
                with patch.dict(os.environ, {"QNAP_DOCKER_ENABLED": "true", "QNAP_DOCKER_SOCKET_PATH": socket_path}, clear=True):
                    client = DockerEngineClient.from_environment()
                self.assertTrue(client.enabled)
                self.assertTrue(client.configuration_status()["socket_available"])
            finally:
                listener.close()

    def test_unknown_enable_value_fails_closed(self):
        with patch.dict(os.environ, {"QNAP_DOCKER_ENABLED": "sometimes"}, clear=True):
            client = DockerEngineClient.from_environment()
        status = client.configuration_status()
        self.assertFalse(status["enabled"])
        self.assertEqual(status["state"], "invalid_configuration")
        self.assertEqual(client.probe()["state"], "invalid_configuration")

    def test_disabled_client_rejects_engine_requests(self):
        client = DockerEngineClient("/var/run/docker.sock", enabled=False)
        with self.assertRaises(DockerEngineError) as caught:
            client.list_containers()
        self.assertEqual(caught.exception.code, "docker_engine_disabled")

    def test_invalid_socket_path_fails_closed_when_explicitly_enabled(self):
        with patch.dict(os.environ, {"QNAP_DOCKER_ENABLED": "true", "QNAP_DOCKER_SOCKET_PATH": "tcp://127.0.0.1:2375"}, clear=True):
            client = DockerEngineClient.from_environment()
        self.assertFalse(client.configuration_status()["configured"])
        self.assertEqual(client.probe()["state"], "disconnected")
        self.assertEqual(client.probe()["error"]["code"], "invalid_configuration")


class DockerEngineComposeTests(unittest.TestCase):
    """V11 enables container management in the default deployment file
    (operators and administrators only); the old opt-in override is gone."""

    def test_default_compose_enables_docker_with_the_socket(self):
        import yaml
        root = Path(__file__).resolve().parents[1]
        service = yaml.safe_load((root / "docker-compose.yml").read_text(encoding="utf-8"))["services"]["qnap-monitoring"]
        self.assertIn("/var/run/docker.sock:/var/run/docker.sock", service["volumes"])
        self.assertEqual(service["environment"]["QNAP_DOCKER_ENABLED"], "true")
        self.assertEqual(service["environment"]["QNAP_DOCKER_MUTATIONS_ENABLED"], "true")
        self.assertFalse((root / "docker-compose.docker-engine.yml").exists())

    def test_socket_risk_is_documented(self):
        root = Path(__file__).resolve().parents[1]
        compose = (root / "docker-compose.yml").read_text(encoding="utf-8").lower()
        self.assertIn("equivalent to root", compose)
        readme = (root / "V11_T03_2_DOCKER_SOCKET.md").read_text(encoding="utf-8").lower()
        self.assertIn("root", readme)
        self.assertIn("read_only", readme)
        self.assertIn("does not", readme)


if __name__ == "__main__":
    unittest.main()
