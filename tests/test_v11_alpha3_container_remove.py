"""Deleting containers and pruning images (11.0.0-alpha.5)."""
from __future__ import annotations

import asyncio
import os
import unittest
from unittest.mock import patch

from app.services.docker_container_ops import DockerContainerOperations, is_management_container
from app.services.docker_engine import DockerEngineError

CID = "a" * 64
SELF = "b" * 64


class FakeEngine:
    mutations_enabled = True

    def __init__(self):
        self.calls = []

    @staticmethod
    def validate_container_id(value):
        if value not in (CID, SELF):
            raise DockerEngineError("invalid_container_id", "invalid")
        return value

    def inspect_container(self, value):
        return {"id": value, "name": "qnap-monitoring" if value == SELF else "jellyfin"}

    def remove_container(self, value, force=False):
        self.calls.append(("remove", value, force))
        return {"container_id": value, "removed": True, "volumes_removed": False}

    def prune_images(self):
        self.calls.append(("prune",))
        return {"images_deleted": 3, "space_reclaimed_bytes": 1024}


class Tasks:
    def __init__(self):
        self.handlers = {}

    def register_handler(self, name, handler):
        self.handlers[name] = handler


async def no_progress(_):
    return None


class RemoveTests(unittest.TestCase):
    def setUp(self):
        self.engine = FakeEngine()
        self.tasks = Tasks()
        DockerContainerOperations(self.engine).register(self.tasks)

    def run_task(self, name, request):
        return asyncio.run(self.tasks.handlers[name](request, no_progress))

    def test_remove_needs_confirmation_and_keeps_volumes(self):
        with self.assertRaises(DockerEngineError):
            self.run_task("container.remove", {"container_id": CID})
        result = self.run_task("container.remove", {"container_id": CID, "confirm": True})
        self.assertEqual(self.engine.calls, [("remove", CID, True)])
        self.assertFalse(result["volumes_removed"])
        self.assertEqual(result["name"], "jellyfin")

    def test_the_panel_cannot_delete_itself(self):
        with self.assertRaises(DockerEngineError) as raised:
            self.run_task("container.remove", {"container_id": SELF, "confirm": True})
        self.assertEqual(raised.exception.code, "management_container_protected")
        self.assertEqual(self.engine.calls, [])

    def test_prune(self):
        self.assertEqual(self.run_task("image.prune", {})["images_deleted"], 3)

    @patch.dict(os.environ, {"HOSTNAME": "cafebabe1234", "QNAP_MANAGEMENT_CONTAINER_NAME": "qm"})
    def test_management_container_by_hostname_or_name(self):
        self.assertTrue(is_management_container("cafebabe1234" + "0" * 52))
        self.assertTrue(is_management_container(CID, "/qm"))
        self.assertFalse(is_management_container(CID, "jellyfin"))


if __name__ == "__main__":
    unittest.main()
