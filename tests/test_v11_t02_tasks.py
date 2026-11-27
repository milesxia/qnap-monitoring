from __future__ import annotations

import asyncio
import sqlite3
import tempfile
import unittest
from pathlib import Path

from app.api import docker
from app.auth.dependencies import require_role
from app.services.docker_tasks import DockerTaskManager, EventBus, TaskStore
from app.storage.docker_db import DockerDB


class TaskStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "app.db"
        DockerDB(self.path).initialize()
        self.store = TaskStore(self.path)

    def tearDown(self):
        self.temp.cleanup()

    def test_enqueue_redacts_nested_secrets_and_persists(self):
        task = self.store.enqueue(
            "container.inspect",
            {"name": "web", "password": "do-not-store", "nested": {"api_key": "secret", "enabled": True}},
            7,
            None,
        )
        self.assertEqual(task["status"], "queued")
        self.assertEqual(task["request"]["password"], "[REDACTED]")
        self.assertEqual(task["request"]["nested"]["api_key"], "[REDACTED]")
        self.assertNotIn("do-not-store", str(task))

    def test_rejects_invalid_task_type_and_non_object_payload(self):
        with self.assertRaises(ValueError):
            self.store.enqueue("../shell", {}, None, None)
        with self.assertRaises(ValueError):
            self.store.enqueue("container.inspect", ["not", "an", "object"], None, None)

    def test_rejects_oversized_payload(self):
        with self.assertRaises(ValueError):
            self.store.enqueue("container.inspect", {f"value_{index}": "x" * 16000 for index in range(5)}, None, None)

    def test_claim_only_registered_task_types_and_is_atomic(self):
        self.store.enqueue("not.registered", {}, None, None)
        self.store.enqueue("container.inspect", {"name": "web"}, None, None)
        claimed = self.store.claim_next(("container.inspect",))
        self.assertEqual(claimed["task_type"], "container.inspect")
        self.assertEqual(claimed["status"], "running")
        self.assertIsNone(self.store.claim_next(("container.inspect",)))

    def test_cancel_only_queued_task(self):
        queued = self.store.enqueue("queued.type", {}, None, None)
        cancelled = self.store.cancel_queued(queued["id"])
        self.assertEqual(cancelled["status"], "cancelled")
        running = self.store.enqueue("running.type", {}, None, None)
        self.store.claim_next(("running.type",))
        self.assertEqual(self.store.cancel_queued(running["id"])["status"], "running")

    def test_text_redaction_covers_bearer_and_access_token(self):
        task = self.store.enqueue("error.test", {}, None, None)
        failed = self.store.finish(
            task["id"],
            "failed",
            {},
            "access_token=abc123 password=hunter2 Bearer abc.def.ghi",
        )
        self.assertNotIn("abc123", failed["error_message"])
        self.assertNotIn("hunter2", failed["error_message"])
        self.assertNotIn("abc.def.ghi", failed["error_message"])

    def test_running_tasks_are_recovered_after_process_restart(self):
        task = self.store.enqueue("restart.test", {}, None, None)
        self.store.claim_next(("restart.test",))
        self.assertEqual(self.store.recover_interrupted(), 1)
        recovered = self.store.get(task["id"])
        self.assertEqual(recovered["status"], "failed")
        self.assertIn("outcome is unknown", recovered["error_message"])

    def test_result_is_redacted_and_size_limited(self):
        task = self.store.enqueue("result.test", {}, None, None)
        done = self.store.finish(task["id"], "succeeded", {"ok": True, "access_token": "hidden"})
        self.assertEqual(done["status"], "succeeded")
        self.assertEqual(done["result"]["access_token"], "[REDACTED]")
        with self.assertRaises(ValueError):
            self.store.finish(task["id"], "failed", {f"output_{index}": "x" * 16000 for index in range(5)})

    def test_existing_v10_tables_remain_untouched(self):
        with sqlite3.connect(self.path) as conn:
            conn.execute("CREATE TABLE legacy_probe(id INTEGER PRIMARY KEY, value TEXT)")
            conn.execute("INSERT INTO legacy_probe(value) VALUES('keep')")
        task = self.store.enqueue("probe.run", {}, None, None)
        self.assertIsNotNone(self.store.get(task["id"]))
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(conn.execute("SELECT value FROM legacy_probe").fetchone()[0], "keep")


class EventBusTests(unittest.IsolatedAsyncioTestCase):
    async def test_event_bus_fans_out_and_bounds_queue(self):
        bus = EventBus(queue_size=10)
        queue = await bus.subscribe()
        for index in range(15):
            await bus.publish("task.progress", {"index": index})
        self.assertEqual(queue.qsize(), 10)
        self.assertEqual((await queue.get())["data"]["index"], 5)
        await bus.unsubscribe(queue)
        await bus.publish("task.finished", {"ok": True})
        self.assertEqual(queue.qsize(), 9)

    async def test_event_redacts_secrets_and_rejects_invalid_type(self):
        bus = EventBus()
        queue = await bus.subscribe()
        await bus.publish("task.progress", {"access_token": "hidden", "message": "Bearer abc.def"})
        event = await queue.get()
        self.assertEqual(event["data"]["access_token"], "[REDACTED]")
        self.assertNotIn("abc.def", str(event))
        with self.assertRaises(ValueError):
            await bus.publish("bad\nevent", {})

    async def test_event_payload_is_bounded(self):
        bus = EventBus()
        queue = await bus.subscribe()
        await bus.publish("task.progress", {f"blob_{index}": "x" * 4000 for index in range(5)})
        event = await queue.get()
        self.assertTrue(event["data"]["truncated"])


class DockerTaskManagerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "app.db"
        DockerDB(self.path).initialize()
        self.manager = DockerTaskManager(self.path, poll_interval=0.05)

    async def asyncTearDown(self):
        await self.manager.stop()
        self.temp.cleanup()

    async def test_worker_runs_registered_handler_and_emits_progress(self):
        events = await self.manager.events.subscribe()

        async def handler(request, progress):
            await progress({"percent": 50})
            return {"container": request["container"]}

        self.manager.register_handler("container.inspect", handler)
        await self.manager.start()
        await self.manager.start()  # idempotent
        task = await self.manager.enqueue("container.inspect", {"container": "web"}, requested_by=2)
        final = None
        for _ in range(40):
            await asyncio.sleep(0.05)
            final = self.manager.get_task(task["id"])
            if final and final["status"] in {"succeeded", "failed"}:
                break
        self.assertEqual(final["status"], "succeeded")
        self.assertEqual(final["result"]["container"], "web")
        # The task row is committed before the worker publishes task.succeeded.
        # Wait for the terminal event instead of racing the DB poll against publish().
        event_types = []
        terminal_event_deadline = asyncio.get_running_loop().time() + 2.0
        while "task.succeeded" not in event_types:
            remaining = terminal_event_deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                break
            try:
                event = await asyncio.wait_for(events.get(), timeout=remaining)
            except asyncio.TimeoutError:
                break
            event_types.append(event["type"])
        self.assertIn("task.queued", event_types)
        self.assertIn("task.started", event_types)
        self.assertIn("task.progress", event_types)
        self.assertIn("task.succeeded", event_types)
        await self.manager.events.unsubscribe(events)

    async def test_handler_failure_is_persisted(self):
        async def handler(request, progress):
            raise RuntimeError("controlled test failure")

        self.manager.register_handler("test.fail", handler)
        await self.manager.start()
        task = await self.manager.enqueue("test.fail", {})
        final = None
        for _ in range(40):
            await asyncio.sleep(0.05)
            final = self.manager.get_task(task["id"])
            if final and final["status"] == "failed":
                break
        self.assertEqual(final["status"], "failed")
        self.assertIn("controlled test failure", final["error_message"])

    async def test_duplicate_handler_registration_is_rejected(self):
        async def handler(request, progress):
            return {}
        self.manager.register_handler("same.type", handler)
        with self.assertRaises(ValueError):
            self.manager.register_handler("same.type", handler)

    async def test_unregistered_task_remains_queued(self):
        await self.manager.start()
        task = await self.manager.enqueue("future.module.task", {})
        await asyncio.sleep(0.15)
        self.assertEqual(self.manager.get_task(task["id"])["status"], "queued")


class DockerTaskApiContractTests(unittest.TestCase):
    def test_task_endpoints_exist_and_require_operator(self):
        routes = {route.path: route for route in docker.router.routes}
        self.assertIn("/api/docker/tasks", routes)
        self.assertIn("/api/docker/tasks/{task_id}", routes)
        self.assertIn("/api/docker/tasks/{task_id}/cancel", routes)
        self.assertIn("/api/docker/events", routes)
        for path in ("/api/docker/tasks", "/api/docker/tasks/{task_id}", "/api/docker/tasks/{task_id}/cancel", "/api/docker/events"):
            route = routes[path]
            dependencies = [dependency.call for dependency in route.dependant.dependencies]
            self.assertIn(require_role("operator").__closure__[0].cell_contents.__class__, []) if False else None
            self.assertTrue(dependencies)
            role_dependency = next((dep for dep in dependencies if getattr(dep, "__name__", "") == "dependency"), None)
            self.assertIsNotNone(role_dependency)
            self.assertEqual(role_dependency.__closure__[0].cell_contents, "operator")


if __name__ == "__main__":
    unittest.main()
