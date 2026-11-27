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


class DockerEngineComposeOverrideTests(unittest.TestCase):
    def test_optional_override_is_explicit_and_does_not_change_default_compose(self):
        root = Path(__file__).resolve().parents[1]
        override = root / "docker-compose.docker-engine.yml"
        default = root / "docker-compose.yml"
        self.assertTrue(override.is_file())
        override_text = override.read_text(encoding="utf-8")
        default_text = default.read_text(encoding="utf-8")
        self.assertIn("QNAP_DOCKER_ENABLED: \"true\"", override_text)
        self.assertIn("source: /var/run/docker.sock", override_text)
        self.assertIn("target: /var/run/docker.sock", override_text)
        self.assertNotIn("/var/run/docker.sock", default_text)
        self.assertNotIn("QNAP_DOCKER_ENABLED", default_text)

    def test_override_documents_root_equivalent_socket_risk(self):
        root = Path(__file__).resolve().parents[1]
        readme = (root / "V11_T03_2_DOCKER_SOCKET.md").read_text(encoding="utf-8").lower()
        self.assertIn("root", readme)
        self.assertIn("read_only", readme)
        self.assertIn("does not", readme)


if __name__ == "__main__":
    unittest.main()
