from __future__ import annotations

import asyncio
import unittest
from unittest.mock import patch

from app.services.docker_engine import DockerEngineClient, DockerEngineError
from app.services.docker_network_volume_ops import DockerNetworkVolumeOperations

CID = "a" * 64
NID = "b" * 64


class DockerAttachmentEngineTests(unittest.TestCase):
    def setUp(self):
        self.engine = DockerEngineClient("/tmp/docker.sock", enabled=True, mutations_enabled=True)

    def test_connect_posts_only_validated_container_and_aliases(self):
        with patch.object(self.engine, "inspect_network", return_value={"id": NID, "name": "app-net"}), patch.object(self.engine, "_request", return_value=None) as req:
            result = self.engine.connect_container_network("app-net", CID, ["web", "frontend-1"])
        self.assertTrue(result["connected"])
        args, kwargs = req.call_args
        self.assertEqual(args[0], f"/networks/{NID}/connect")
        self.assertEqual(kwargs["method"], "POST")
        self.assertEqual(kwargs["json_body"], {"Container": CID, "EndpointConfig": {"Aliases": ["web", "frontend-1"]}})

    def test_connect_rejects_reserved_network(self):
        with self.assertRaises(DockerEngineError) as ctx:
            self.engine.connect_container_network("bridge", CID, [])
        self.assertEqual(ctx.exception.code, "reserved_network")

    def test_connect_rejects_bad_alias(self):
        with self.assertRaises(DockerEngineError) as ctx:
            self.engine.connect_container_network(NID, CID, ["bad alias"])
        self.assertEqual(ctx.exception.code, "invalid_network_alias")

    def test_disconnect_requires_mutations(self):
        self.engine.mutations_enabled = False
        with self.assertRaises(DockerEngineError) as ctx:
            self.engine.disconnect_container_network(NID, CID)
        self.assertEqual(ctx.exception.code, "docker_mutations_disabled")

    def test_disconnect_is_non_forced(self):
        with patch.object(self.engine, "inspect_network", return_value={"id": NID, "name": "app-net"}), patch.object(self.engine, "_request", return_value=None) as req:
            result = self.engine.disconnect_container_network("app-net", CID)
        self.assertTrue(result["disconnected"])
        self.assertEqual(req.call_args.args[0], f"/networks/{NID}/disconnect")
        self.assertEqual(req.call_args.kwargs["json_body"], {"Container": CID, "Force": False})

    def test_container_attachments_returns_network_and_mount_map(self):
        with patch.object(self.engine, "inspect_container", return_value={"id": CID, "name": "web", "mounts": [{"Type": "volume", "Source": "/var/lib/docker/volumes/data/_data", "Destination": "/data", "RW": True, "Mode": "rw"}]}) as inspect, patch.object(self.engine, "_request", return_value={"NetworkSettings": {"Networks": {"app": {"NetworkID": NID, "IPAddress": "172.20.0.2", "Aliases": ["web"]}}}}):
            result = self.engine.container_attachments(CID)
        self.assertEqual(result["network_count"], 1)
        self.assertEqual(result["mount_count"], 1)
        self.assertEqual(result["networks"][0]["name"], "app")
        self.assertEqual(result["mounts"][0]["destination"], "/data")

    def test_volume_usage_fails_closed_on_incomplete_inventory(self):
        with patch.object(self.engine, "inspect_volume", return_value={}), patch.object(self.engine, "_request", return_value=None):
            with self.assertRaises(DockerEngineError) as ctx:
                self.engine.volume_usage("data")
        self.assertEqual(ctx.exception.code, "volume_usage_unknown")


class DockerAttachmentTaskTests(unittest.TestCase):
    def test_handlers_are_registered(self):
        class Tasks:
            def __init__(self): self.handlers = {}
            def register_handler(self, name, handler): self.handlers[name] = handler
        tasks = Tasks()
        DockerNetworkVolumeOperations(DockerEngineClient("/tmp/docker.sock", enabled=True, mutations_enabled=True)).register(tasks)
        self.assertIn("network.connect", tasks.handlers)
        self.assertIn("network.disconnect", tasks.handlers)


if __name__ == "__main__":
    unittest.main()
