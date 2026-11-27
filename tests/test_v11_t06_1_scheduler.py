from __future__ import annotations

import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from app.services.automation_scheduler import AutomationScheduler, AutomationSchedulerError, next_occurrence
from app.storage.automation_schedule_db import AutomationScheduleStore


class FakeEngine:
    enabled = True
    mutations_enabled = True

    def __init__(self, items):
        self.items = items
        self.truncated = False

    def list_containers(self, limit=200):
        return {"items": self.items, "truncated": self.truncated}


class FakeTasks:
    def __init__(self):
        self.calls = []

    async def enqueue(self, task_type, payload, requested_by=None):
        self.calls.append((task_type, payload, requested_by))
        return {"task_id": f"task-{len(self.calls)}"}


class AutomationScheduleStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "app.db"
        self.store = AutomationScheduleStore(self.db)

    def tearDown(self):
        self.temp.cleanup()

    def _data(self, **changes):
        data = {
            "name": "Nightly restart",
            "schedule_type": "daily",
            "schedule": {"time": "02:30"},
            "timezone": "Asia/Shanghai",
            "target": {"kind": "container_restart", "container_ids": ["a" * 64]},
            "enabled": True,
            "missed_policy": "skip",
            "stagger_seconds": 0,
            "readiness_delay_seconds": 0,
            "readiness_timeout_seconds": 120,
            "next_run_at": int(time.time()) + 3600,
        }
        data.update(changes)
        return data

    def test_migration_preserves_existing_tables_and_rows(self):
        import sqlite3
        conn = sqlite3.connect(self.db)
        conn.execute("CREATE TABLE existing_users(id INTEGER PRIMARY KEY, username TEXT)")
        conn.execute("INSERT INTO existing_users(username) VALUES('admin')")
        conn.commit()
        conn.close()
        store = AutomationScheduleStore(self.db)
        conn = sqlite3.connect(self.db)
        row = conn.execute("SELECT username FROM existing_users").fetchone()
        conn.close()
        self.assertEqual(row[0], "admin")
        self.assertEqual(store.list(), [])

    def test_create_update_delete_schedule(self):
        item = self.store.create(self._data())
        self.assertEqual(item["name"], "Nightly restart")
        updated = self.store.update(item["schedule_id"], {"name": "Weekly restart"})
        self.assertEqual(updated["name"], "Weekly restart")
        self.assertTrue(self.store.delete(item["schedule_id"]))
        self.assertIsNone(self.store.get(item["schedule_id"]))

    def test_claim_due_is_atomic_and_lease_protected(self):
        now = int(time.time())
        item = self.store.create(self._data(next_run_at=now - 1))
        claimed = self.store.claim_due("owner-a", now, 45, lambda item, current: current + 3600)
        self.assertEqual(len(claimed), 1)
        self.assertEqual(claimed[0]["schedule_id"], item["schedule_id"])
        blocked = self.store.claim_due("owner-b", now, 45, lambda item, current: current + 3600)
        self.assertEqual(blocked, [])

    def test_duplicate_due_run_is_not_created(self):
        now = int(time.time())
        item = self.store.create(self._data(next_run_at=now - 1))
        first = self.store.claim_due("owner-a", now, 45, lambda item, current: current + 3600)
        self.assertEqual(len(first), 1)
        self.store.release_lease("owner-a")
        second = self.store.claim_due("owner-b", now + 1, 45, lambda item, current: current + 3600)
        self.assertEqual(second, [])

    def test_run_history_is_bounded_and_persisted(self):
        item = self.store.create(self._data())
        now = int(time.time())
        due = self.store.create(self._data(name="Second", next_run_at=now - 1))
        claimed = self.store.claim_due("owner", now, 45, lambda item, current: current + 3600)
        self.store.finish_run(claimed[0]["run_id"], "submitted", ["task-1"], detail={"count": 1})
        history = self.store.history(due["schedule_id"], 10)
        self.assertEqual(history[0]["status"], "submitted")
        self.assertEqual(history[0]["task_ids"], ["task-1"])

    def test_old_dispatching_runs_are_marked_interrupted_without_retry(self):
        now = int(time.time())
        due = self.store.create(self._data(next_run_at=now - 1))
        claimed = self.store.claim_due("owner", now, 45, lambda item, current: current + 3600)
        with self.store._connection() as conn:
            conn.execute("UPDATE automation_schedule_runs SET created_at=? WHERE run_id=?", (now - 600, claimed[0]["run_id"]))
            conn.commit()
        recovered = self.store.recover_interrupted_runs(120)
        self.assertEqual(recovered, 1)
        history = self.store.history(due["schedule_id"], 1)
        self.assertEqual(history[0]["status"], "interrupted")
        self.assertEqual(history[0]["error_code"], "scheduler_process_lost")


class ScheduleCalculationTests(unittest.TestCase):
    def test_daily_timezone_calculation(self):
        now = int(time.time())
        next_run = next_occurrence({"schedule_type": "daily", "schedule": {"time": "02:30"}, "timezone": "Asia/Shanghai"}, now)
        self.assertGreater(next_run, now)
        self.assertLessEqual(next_run - now, 24 * 3600 + 60)

    def test_weekly_schedule(self):
        now = int(time.time())
        next_run = next_occurrence({"schedule_type": "weekly", "schedule": {"time": "03:00", "weekdays": [0, 2, 4]}, "timezone": "UTC"}, now)
        self.assertGreater(next_run, now)

    def test_every_n_days_schedule(self):
        now = int(time.time())
        next_run = next_occurrence({"schedule_type": "every_n_days", "schedule": {"time": "01:00", "interval_days": 3, "anchor_date": "2026-01-01"}, "timezone": "UTC"}, now)
        self.assertGreater(next_run, now)

    def test_invalid_timezone_is_rejected(self):
        with self.assertRaises(AutomationSchedulerError):
            next_occurrence({"schedule_type": "daily", "schedule": {"time": "02:00"}, "timezone": "Not/AZone"}, int(time.time()))

    def test_invalid_weekdays_are_rejected(self):
        with self.assertRaises(AutomationSchedulerError):
            next_occurrence({"schedule_type": "weekly", "schedule": {"time": "02:00", "weekdays": [7]}, "timezone": "UTC"}, int(time.time()))


class AutomationSchedulerDispatchTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = AutomationScheduleStore(Path(self.temp.name) / "app.db")
        self.engine = FakeEngine([{"id": "a" * 64, "name": "media", "state": "running", "health": "healthy"}])
        self.tasks = FakeTasks()
        self.scheduler = AutomationScheduler(self.store, self.tasks, self.engine)

    async def asyncTearDown(self):
        await self.scheduler.stop()
        self.temp.cleanup()

    def _schedule(self, **changes):
        data = {
            "name": "Media restart",
            "schedule_type": "daily",
            "schedule": {"time": "02:30"},
            "timezone": "UTC",
            "target": {"kind": "container_restart", "container_ids": ["a" * 64]},
            "enabled": True,
            "missed_policy": "run_once",
            "stagger_seconds": 0,
            "readiness_delay_seconds": 0,
            "readiness_timeout_seconds": 10,
            "next_run_at": int(time.time()) + 3600,
        }
        data.update(changes)
        return data

    def _claim(self, target=None):
        now = int(time.time())
        data = self._schedule(next_run_at=now - 1)
        if target is not None:
            data["target"] = target
        self.store.create(data)
        claimed = self.store.claim_due(self.scheduler.owner_id, now, 45, lambda item, current: current + 3600)
        self.assertEqual(len(claimed), 1)
        return claimed[0]

    async def test_dispatch_uses_persistent_task_queue(self):
        schedule = self._claim()
        await self.scheduler._dispatch(schedule)
        self.assertEqual(self.tasks.calls[0][0], "container.restart")
        self.assertEqual(self.tasks.calls[0][1]["container_id"], "a" * 64)

    async def test_create_schedule_validates_current_container_inventory(self):
        data = self._schedule()
        created = self.scheduler.create_schedule(data)
        self.assertEqual(created["name"], "Media restart")
        self.engine.items = []
        with self.assertRaises(AutomationSchedulerError):
            self.scheduler.create_schedule(self._schedule(name="Missing container"))

    async def test_create_schedule_rejects_management_container(self):
        self.engine.items = [{"id": "b" * 64, "name": "qnap-monitoring", "state": "running"}]
        with self.assertRaises(AutomationSchedulerError):
            self.scheduler.create_schedule(self._schedule(target={"kind": "container_restart", "container_ids": ["b" * 64]}))

    async def test_create_schedule_requires_mutations_enabled(self):
        self.engine.mutations_enabled = False
        with self.assertRaises(AutomationSchedulerError):
            self.scheduler.create_schedule(self._schedule())

    async def test_management_container_is_protected(self):
        self.engine.items = [{"id": "b" * 64, "name": "qnap-monitoring", "state": "running"}]
        schedule = self._claim(target={"kind": "container_restart", "container_ids": ["b" * 64]})
        await self.scheduler._dispatch(schedule)
        self.assertEqual(self.tasks.calls, [])
        self.assertEqual(self.store.history(schedule["schedule_id"], 1)[0]["status"], "failed")

    async def test_truncated_inventory_fails_closed(self):
        self.engine.truncated = True
        schedule = self._claim()
        await self.scheduler._dispatch(schedule)
        self.assertEqual(self.tasks.calls, [])
        self.assertEqual(self.store.history(schedule["schedule_id"], 1)[0]["status"], "failed")

    async def test_missing_container_fails_closed(self):
        self.engine.items = []
        schedule = self._claim()
        await self.scheduler._dispatch(schedule)
        self.assertEqual(self.tasks.calls, [])
        self.assertEqual(self.store.history(schedule["schedule_id"], 1)[0]["status"], "failed")

    async def test_mutations_disabled_fails_closed(self):
        self.engine.mutations_enabled = False
        schedule = self._claim()
        await self.scheduler._dispatch(schedule)
        self.assertEqual(self.tasks.calls, [])
        self.assertEqual(self.store.history(schedule["schedule_id"], 1)[0]["status"], "failed")


if __name__ == "__main__":
    unittest.main()
