from __future__ import annotations

import asyncio
import tempfile
import unittest
import sys
import types
from pathlib import Path

if "app.config" not in sys.modules:
    config_module = types.ModuleType("app.config")
    config_module.settings = types.SimpleNamespace(app_db=Path(tempfile.gettempdir()) / "qnap-monitoring-test-app.db")
    sys.modules["app.config"] = config_module

from app.services.automation_update_manager import AutomationUpdateManager, AutomationUpdateError
from app.services.automation_update_store import AutomationUpdateStore


OLD_ID = "a" * 64
NEW_ID = "b" * 64
OLD_IMAGE = "sha256:" + "1" * 64
NEW_IMAGE = "sha256:" + "2" * 64


class FakeTasks:
    def __init__(self):
        self.handlers = {}
        self.enqueued = []

    def register_handler(self, name, handler):
        if name in self.handlers:
            raise ValueError("duplicate")
        self.handlers[name] = handler

    async def enqueue(self, name, payload, requested_by=None):
        item = {"task_id": str(len(self.enqueued) + 1), "task_type": name, "payload": payload, "requested_by": requested_by}
        self.enqueued.append(item)
        return item


class FakeEngine:
    enabled = True
    mutations_enabled = True

    def __init__(self):
        self.current_id = OLD_ID
        self.image_id = OLD_IMAGE
        self.pulled_image_id = NEW_IMAGE
        self.name = "media-app"
        self.state = "running"
        self.health = "healthy"
        self.removed = []
        self.renames = []
        self.disconnected = []
        self.connected = []
        self.pull_calls = 0
        self.pull_refs = []
        self.tag_calls = []
        self.events = []
        self.stats = {"cpu_percent": 1.0, "memory_percent": 10.0}
        self.containers = {
            OLD_ID: {"id": OLD_ID, "name": self.name, "state": "running", "image_id": OLD_IMAGE, "image": "example/media:latest"}
        }

    def list_containers(self, limit=200):
        return {"items": list(self.containers.values()), "truncated": False, "count": len(self.containers)}

    def inspect_container_for_recreate(self, container_id):
        item = self.containers.get(container_id)
        if item is None:
            raise RuntimeError("missing container")
        return {
            "id": container_id,
            "name": item["name"],
            "image_id": item["image_id"],
            "config": {"Image": item["image"], "Env": ["TOKEN=secret"], "Labels": {"test": "yes"}},
            "host_config": {"NetworkMode": "bridge", "Mounts": [{"Type": "volume", "Source": "data", "Target": "/data"}]},
            "networking_config": {"EndpointsConfig": {"bridge": {"Aliases": ["media-app"]}}},
            "state": {"Status": item["state"]},
        }

    def inspect_image(self, reference):
        if reference == OLD_IMAGE:
            return {"id": OLD_IMAGE, "digests": ["example/media@sha256:" + "1" * 64]}
        if reference in {"example/media:latest", "example/media"}:
            return {"id": self.pulled_image_id, "digests": ["example/media@sha256:" + "2" * 64]}
        return {"id": self.image_id, "digests": []}

    def pull_image(self, reference, tag=None, on_progress=None):
        self.pull_calls += 1
        self.pull_refs.append((reference, tag))
        return {"layer_count": 2}

    def tag_image(self, source, repository, tag=None):
        self.tag_calls.append((source, repository, tag))
        return {"tagged": True}

    def stop_container(self, container_id):
        self.containers[container_id]["state"] = "exited"
        return {"container_id": container_id}

    def rename_container(self, container_id, name):
        self.containers[container_id]["name"] = name
        self.renames.append((container_id, name))
        return {"container_id": container_id, "name": name}

    def create_container_from_snapshot(self, snapshot, image_reference, name, expected_image_id=None):
        self.asserted_image = (image_reference, expected_image_id)
        self.containers[NEW_ID] = {"id": NEW_ID, "name": name, "state": "created", "image_id": expected_image_id, "image": image_reference}
        return {"id": NEW_ID, "warnings": []}

    def start_container(self, container_id):
        self.containers[container_id]["state"] = "running"
        return {"container_id": container_id}

    def inspect_container(self, container_id):
        item = self.containers[container_id]
        return {"id": container_id, "state": {"Status": item["state"]}, "health": {"status": self.health}}

    def remove_container(self, container_id):
        self.removed.append(container_id)
        self.containers.pop(container_id, None)
        return {"container_id": container_id, "removed": True, "volumes_removed": False}

    def disconnect_container_network(self, network, container_id):
        self.disconnected.append((network, container_id))

    def connect_container_network_config(self, network, container_id, config):
        self.connected.append((network, container_id, config))

    def container_events(self, since, until):
        events, self.events = self.events, []
        return events

    def container_stats(self, container_id):
        return {"stats": dict(self.stats)}

    def remove_image(self, image_id):
        return {"id": image_id, "removed": True}


class AutomationUpdateManagerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "app.db"
        self.store = AutomationUpdateStore(self.db, key_path=Path(self.tmp.name) / "navigation.key")
        self.tasks = FakeTasks()
        self.engine = FakeEngine()
        self.manager = AutomationUpdateManager(self.store, self.tasks, self.engine, poll_seconds=15)
        self.manager._rebind_navigation = lambda old_id, new_id, plan: None
        self.manager._identity_key = lambda container_id, item=None: None

    def tearDown(self):
        self.tmp.cleanup()

    def test_policy_is_opt_in_and_management_container_is_blocked(self):
        policy = self.manager.save_policy(OLD_ID, {})
        self.assertFalse(policy["auto_update_enabled"])
        self.assertFalse(policy["recovery_enabled"])
        self.engine.containers[OLD_ID]["name"] = "qnap-monitoring"
        with self.assertRaises(AutomationUpdateError) as ctx:
            self.manager.save_policy(OLD_ID, {"auto_update_enabled": True})
        self.assertEqual(ctx.exception.code, "management_container_protected")

    def test_preview_compares_resolved_image_ids(self):
        result = self.manager.preview_update(OLD_ID)
        self.assertTrue(result["update_available"])
        self.assertEqual(result["current_image_id"], OLD_IMAGE)
        self.assertEqual(result["latest_image_id"], NEW_IMAGE)
        self.assertTrue(result["requires_confirmation"])
        self.assertFalse(result["data_rollback"])

    def test_no_update_when_image_id_is_unchanged(self):
        self.engine.pulled_image_id = OLD_IMAGE
        result = self.manager.preview_update(OLD_ID)
        self.assertFalse(result["update_available"])
        self.assertEqual(result["reason"], "already_current")

    def test_successful_update_preserves_old_backup_and_uses_same_mounts(self):
        self.store.upsert_policy(OLD_ID, {"auto_update_enabled": True})
        preview = self.manager.preview_update(OLD_ID)
        self.store.mark_plan_queued(preview["plan_id"])
        progress = []
        async def emit(item):
            progress.append(item)
        result = asyncio.run(self.manager._run_update({"plan_id": preview["plan_id"]}, emit))
        self.assertEqual(result["status"], "succeeded")
        self.assertIn(OLD_ID, self.engine.containers)
        self.assertEqual(self.engine.containers[OLD_ID]["state"], "exited")
        self.assertEqual(self.engine.containers[OLD_ID]["name"].split("-")[0], "qnap")
        self.assertIn(NEW_ID, self.engine.containers)
        self.assertEqual(self.engine.asserted_image, ("example/media:latest", NEW_IMAGE))
        self.assertNotIn(OLD_ID, self.engine.removed)
        self.assertFalse(result["volumes_removed"])
        self.assertEqual(self.store.get_policy(NEW_ID)["auto_update_enabled"], True)

    def test_failed_health_check_restores_old_container(self):
        preview = self.manager.preview_update(OLD_ID)
        self.store.mark_plan_queued(preview["plan_id"])
        self.engine.health = "unhealthy"
        async def emit(item):
            return None
        with self.assertRaises(AutomationUpdateError) as ctx:
            asyncio.run(self.manager._run_update({"plan_id": preview["plan_id"]}, emit))
        self.assertEqual(ctx.exception.code, "container_update_failed_rolled_back")
        self.assertEqual(self.engine.containers[OLD_ID]["name"], "media-app")
        self.assertEqual(self.engine.containers[OLD_ID]["state"], "running")
        self.assertNotIn(NEW_ID, self.engine.containers)

    def test_manual_stop_suppresses_automatic_recovery(self):
        self.store.upsert_policy(OLD_ID, {"recovery_enabled": True})
        self.engine.events = [{"Type": "container", "Action": "stop", "time": 100, "Actor": {"ID": OLD_ID, "Attributes": {}}}]
        self.manager._process_events()
        policy = self.store.get_policy(OLD_ID)
        self.assertTrue(policy["manual_stopped"])
        self.assertEqual(self.tasks.enqueued, [])

    def test_abnormal_exit_queues_recovery_when_opted_in(self):
        self.store.upsert_policy(OLD_ID, {"recovery_enabled": True, "recover_on_abnormal_exit": True})
        self.engine.events = [{"Type": "container", "Action": "die", "time": 100, "Actor": {"ID": OLD_ID, "Attributes": {"exitCode": "137"}}}]
        self.manager._process_events()
        self.assertEqual(len(self.tasks.enqueued), 1)
        self.assertEqual(self.tasks.enqueued[0]["task_type"], "container.restart")

    def test_normal_exit_is_not_recovered_by_default(self):
        self.store.upsert_policy(OLD_ID, {"recovery_enabled": True})
        self.engine.events = [{"Type": "container", "Action": "die", "time": 100, "Actor": {"ID": OLD_ID, "Attributes": {"exitCode": "0"}}}]
        self.manager._process_events()
        self.assertEqual(self.tasks.enqueued, [])

    def test_resource_threshold_requires_consecutive_samples(self):
        self.store.upsert_policy(OLD_ID, {"recovery_enabled": True, "cpu_threshold_percent": 80, "threshold_consecutive_samples": 3})
        self.engine.stats = {"cpu_percent": 95, "memory_percent": 20}
        self.manager._poll_resource_recovery()
        self.manager._poll_resource_recovery()
        self.assertEqual(self.tasks.enqueued, [])
        self.manager._poll_resource_recovery()
        self.assertEqual(len(self.tasks.enqueued), 1)

    def test_recovery_circuit_breaker_opens_at_max_attempts(self):
        policy = self.store.upsert_policy(OLD_ID, {"recovery_enabled": True, "max_recovery_attempts": 2, "recovery_cooldown_seconds": 60})
        self.store.set_recovery_state(OLD_ID, last_recovery_at=0)
        self.assertTrue(self.manager._queue_recovery(policy, "unhealthy"))
        policy = self.store.get_policy(OLD_ID)
        self.store.set_recovery_state(OLD_ID, last_recovery_at=0)
        self.assertTrue(self.manager._queue_recovery(policy, "unhealthy"))
        self.assertTrue(self.store.get_policy(OLD_ID)["recovery_circuit_open"])

    def test_mirror_pull_is_enqueued_as_persistent_task(self):
        result = asyncio.run(self.manager.enqueue_pull_image_with_mirror("nginx:latest", "1ms", requested_by=7))
        self.assertEqual(result["task_type"], "image.pull_with_mirror")
        self.assertEqual(result["payload"]["image_reference"], "nginx:latest")
        self.assertEqual(result["requested_by"], 7)

    def test_update_preview_can_use_selected_registry_mirror(self):
        result = self.manager.preview_update(OLD_ID, mirror_id="1ms")
        self.assertTrue(result["update_available"])
        self.assertEqual(self.engine.pull_refs[-1], ("docker.1ms.run/example/media:latest", None))
        self.assertEqual(self.engine.tag_calls[-1], ("docker.1ms.run/example/media:latest", "example/media", "latest"))
        self.assertEqual(result["mirror"]["id"], "1ms")

    def test_policy_persists_selected_mirror(self):
        policy = self.manager.save_policy(OLD_ID, {"mirror_id": "daocloud"})
        self.assertEqual(policy["mirror_id"], "daocloud")
        self.assertEqual(self.store.get_policy(OLD_ID)["mirror_id"], "daocloud")

    def test_batch_enqueue_reports_partial_results(self):
        preview = self.manager.preview_update(OLD_ID)
        result = asyncio.run(self.manager.enqueue_updates([preview["plan_id"], "missing-plan"]))
        self.assertEqual(result["queued_count"], 1)
        self.assertEqual(result["failed_count"], 1)
        self.assertTrue(result["partial"])

    def test_pending_plan_is_rolled_back_on_startup(self):
        preview = self.manager.preview_update(OLD_ID)
        self.store.mark_plan_queued(preview["plan_id"])
        self.store.update_plan(preview["plan_id"], state="old_renamed")
        self.engine.containers[OLD_ID]["name"] = preview["container_name"] + "-backup"
        self.manager._recover_pending_plans()
        self.assertEqual(self.engine.containers[OLD_ID]["name"], "media-app")
        self.assertEqual(self.engine.containers[OLD_ID]["state"], "running")


if __name__ == "__main__":
    unittest.main()
