from __future__ import annotations

import asyncio
import unittest
from pathlib import Path
from unittest.mock import patch

from app.services.docker_engine import DockerEngineClient, DockerEngineError
from app.services.docker_network_volume_ops import DockerNetworkVolumeOperations

NETWORK_ID = "a" * 64
CONTAINER_ID = "b" * 64


class EngineNetworkVolumeTests(unittest.TestCase):
    def setUp(self):
        self.engine = DockerEngineClient("/tmp/docker.sock", enabled=True, mutations_enabled=True)

    def test_network_inspect_normalizes_safe_fields(self):
        payload = {"Id": NETWORK_ID, "Name": "custom", "Driver": "bridge", "Scope": "local", "Internal": True, "Attachable": False, "Containers": {CONTAINER_ID: {}}, "Labels": {"token": "secret"}}
        with patch.object(self.engine, "_request", return_value=payload):
            result = self.engine.inspect_network(NETWORK_ID)
        self.assertEqual(result["container_count"], 1)
        self.assertEqual(result["driver"], "bridge")
        self.assertEqual(result["labels"]["token"], "[REDACTED]")

    def test_network_create_posts_only_bridge_options(self):
        with patch.object(self.engine, "_request", return_value={"Id": NETWORK_ID}) as request:
            result = self.engine.create_network("custom", True, {"purpose": "test"})
        self.assertEqual(result["id"], NETWORK_ID)
        self.assertEqual(request.call_args.kwargs["method"], "POST")
        self.assertEqual(request.call_args.kwargs["json_body"]["Driver"], "bridge")
        self.assertNotIn("Options", request.call_args.kwargs["json_body"])

    def test_network_remove_refuses_reserved_network(self):
        with self.assertRaises(DockerEngineError) as caught:
            self.engine.remove_network("bridge")
        self.assertEqual(caught.exception.code, "reserved_network")

    def test_network_remove_fails_closed_when_container_usage_is_unknown(self):
        with patch.object(self.engine, "inspect_network", return_value={"id": NETWORK_ID, "name": "custom", "container_count": None}), patch.object(self.engine, "_request") as request:
            with self.assertRaises(DockerEngineError) as caught:
                self.engine.remove_network(NETWORK_ID)
        self.assertEqual(caught.exception.code, "network_usage_unknown")
        request.assert_not_called()

    def test_network_remove_refuses_attached_network(self):
        with patch.object(self.engine, "inspect_network", return_value={"id": NETWORK_ID, "name": "custom", "container_count": 1}), patch.object(self.engine, "_request") as request:
            with self.assertRaises(DockerEngineError) as caught:
                self.engine.remove_network(NETWORK_ID)
        self.assertEqual(caught.exception.code, "network_in_use")
        request.assert_not_called()

    def test_network_remove_uses_204_after_usage_check(self):
        with patch.object(self.engine, "inspect_network", return_value={"id": NETWORK_ID, "name": "custom", "container_count": 0}), patch.object(self.engine, "_request", return_value="") as request:
            result = self.engine.remove_network(NETWORK_ID)
        self.assertTrue(result["removed"])
        self.assertEqual(request.call_args.kwargs["accepted_statuses"], (204,))

    def test_volume_create_rejects_non_local_driver(self):
        with self.assertRaises(DockerEngineError) as caught:
            self.engine.create_volume("data", {}, driver="nfs")
        self.assertEqual(caught.exception.code, "unsupported_volume_driver")

    def test_volume_remove_fails_closed_when_container_inventory_truncated(self):
        with patch.object(self.engine, "_request", side_effect=[{"Name": "data", "Driver": "local"}, [{"Id": CONTAINER_ID}] * 201]):
            with self.assertRaises(DockerEngineError) as caught:
                self.engine.remove_volume("data")
        self.assertEqual(caught.exception.code, "volume_usage_unknown")

    def test_volume_remove_refuses_when_mounted(self):
        with patch.object(self.engine, "_request", side_effect=[{"Name": "data", "Driver": "local"}, [{"Id": CONTAINER_ID}], {"Mounts": [{"Type": "volume", "Name": "data", "Destination": "/data"}]}]):
            with self.assertRaises(DockerEngineError) as caught:
                self.engine.remove_volume("data")
        self.assertEqual(caught.exception.code, "volume_in_use")

    def test_volume_remove_deletes_only_after_complete_usage_scan(self):
        with patch.object(self.engine, "_request", side_effect=[{"Name": "data", "Driver": "local"}, [{"Id": CONTAINER_ID}], {"Mounts": [{"Type": "bind", "Name": "", "Destination": "/config"}]}, ""] ) as request:
            result = self.engine.remove_volume("data")
        self.assertTrue(result["removed"])
        self.assertEqual(request.call_args.kwargs["method"], "DELETE")

    def test_volume_remove_fails_closed_on_inspect_error(self):
        with patch.object(self.engine, "_request", side_effect=[{"Name": "data", "Driver": "local"}, [{"Id": CONTAINER_ID}], DockerEngineError("daemon_timeout", "timeout")]):
            with self.assertRaises(DockerEngineError) as caught:
                self.engine.remove_volume("data")
        self.assertEqual(caught.exception.code, "volume_usage_unknown")

    def test_mutation_path_allowlist_rejects_arbitrary_paths(self):
        with patch.object(self.engine, "_socket_ready") as socket_ready:
            with self.assertRaises(DockerEngineError) as caught:
                self.engine._request("/volumes/data/prune", method="DELETE")
        self.assertEqual(caught.exception.code, "invalid_api_path")
        socket_ready.assert_not_called()

    def test_mutations_disabled_prevents_network_and_volume_changes(self):
        client = DockerEngineClient("/tmp/docker.sock", enabled=True, mutations_enabled=False)
        with patch.object(client, "_request") as request:
            for call in (lambda: client.create_network("custom"), lambda: client.create_volume("data"), lambda: client.remove_volume("data")):
                with self.assertRaises(DockerEngineError):
                    call()
        request.assert_not_called()


class NetworkVolumeOperationsTests(unittest.TestCase):
    def test_registers_four_task_handlers(self):
        class FakeTasks:
            def __init__(self): self.handlers = {}
            def register_handler(self, name, handler): self.handlers[name] = handler
        tasks = FakeTasks()
        engine = DockerEngineClient("/tmp/x", enabled=True, mutations_enabled=True)
        DockerNetworkVolumeOperations(engine).register(tasks)
        self.assertEqual(set(tasks.handlers), {"network.create", "network.remove", "volume.create", "volume.remove", "network.connect", "network.disconnect"})

    def test_network_create_rejects_unsupported_driver(self):
        async def run():
            ops = DockerNetworkVolumeOperations(DockerEngineClient("/tmp/x", enabled=True, mutations_enabled=True))
            async def progress(_): pass
            with self.assertRaises(DockerEngineError):
                await ops._network_create({"name": "custom", "driver": "macvlan"}, progress)
        asyncio.run(run())

    def test_volume_create_does_not_forward_driver_options(self):
        async def run():
            class FakeEngine:
                enabled = True
                mutations_enabled = True
                _safe_labels = staticmethod(DockerEngineClient._safe_labels)
                validate_volume_name = staticmethod(DockerEngineClient.validate_volume_name)
                def create_volume(self, name, labels, driver="local"):
                    return {"name": name, "labels": labels, "driver": driver}
            ops = DockerNetworkVolumeOperations(FakeEngine())
            async def progress(_): pass
            result = await ops._volume_create({"name": "data", "driver": "local", "driver_opts": {"device": "/"}}, progress)
            self.assertEqual(result["name"], "data")
            self.assertNotIn("driver_opts", result)
        asyncio.run(run())

    def test_operations_fail_closed_when_mutations_disabled(self):
        async def run():
            ops = DockerNetworkVolumeOperations(DockerEngineClient("/tmp/x", enabled=True, mutations_enabled=False))
            async def progress(_): pass
            with self.assertRaises(DockerEngineError):
                await ops._network_create({"name": "custom"}, progress)
        asyncio.run(run())


class NetworkVolumeApiContractTests(unittest.TestCase):
    def test_network_and_volume_routes_have_role_and_confirmation_boundaries(self):
        source = (Path(__file__).resolve().parents[1] / "app/api/docker.py").read_text(encoding="utf-8")
        for route in ('@router.get("/networks/{reference}")', '@router.get("/volumes/{name}")', '@router.post("/networks/create"', '@router.post("/networks/remove"', '@router.post("/volumes/create"', '@router.post("/volumes/remove"'):
            self.assertIn(route, source)
        self.assertGreaterEqual(source.count('user=Depends(require_role("admin"))'), 3)
        self.assertIn('body.get("confirm") is not True', source)


if __name__ == "__main__":
    unittest.main()
