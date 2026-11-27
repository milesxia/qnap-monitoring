from __future__ import annotations

import asyncio
import copy
from contextlib import asynccontextmanager
from pathlib import Path
import sqlite3
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import FastAPI

from app.api.navigation_identity import router
from app.services.navigation_identity_monitor import NavigationIdentityMonitor
from app.storage.navigation_db import NavigationStore
from app.storage.navigation_identity_db import NavigationIdentityStore


OLD_ID = "a" * 64
NEW_ID = "b" * 64


def container(container_id=OLD_ID, tag="4.8"):
    return {
        "id": container_id, "names": ["emby"], "image": "emby/embyserver:" + tag,
        "state": "running", "status": "Up", "labels": {},
        "ports": [{"PrivatePort": 8096, "PublicPort": 18096, "Type": "tcp"}],
        "mounts": [{"Type": "bind", "Source": "/share/Container/emby/config", "Destination": "/config", "RW": True}],
        "networks": ["media"],
    }


class InventoryFixture:
    """Only the external Docker inventory is a fixture; monitor and stores are real."""
    enabled = True

    def __init__(self, items):
        self._items = copy.deepcopy(items)
        self._lock = threading.Lock()
        self.calls = 0

    def replace(self, items):
        with self._lock:
            self._items = copy.deepcopy(items)

    def list_containers(self, limit=200):
        with self._lock:
            self.calls += 1
            items = copy.deepcopy(self._items[:limit])
            return {"items": items, "count": len(items), "truncated": len(self._items) > limit, "limit": limit}


async def wait_until(predicate, timeout=3.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() >= deadline:
            raise AssertionError("The background identity worker did not finish the expected scan")
        await asyncio.sleep(0.005)


def recording_monitor(events, instances, *, fail_start=False, fail_stop=False):
    class Recorder:
        def __init__(self, engine, database_path):
            self.engine = engine
            self.database_path = Path(database_path)
            self.start_count = 0
            self.stop_count = 0
            self.running = False
            instances.append(self)
            events.append("monitor.construct")

        async def start(self):
            self.start_count += 1
            self.running = True
            events.append("monitor.start")
            if fail_start:
                raise RuntimeError("monitor start failed")

        async def stop(self):
            self.stop_count += 1
            self.running = False
            events.append("monitor.stop")
            if fail_stop:
                raise RuntimeError("monitor stop failed")

    return Recorder


class IdentityRouterLifespanTests(unittest.IsolatedAsyncioTestCase):
    async def test_parent_initialization_precedes_monitor_and_shutdown_order_is_reversed(self):
        events, instances = [], []
        engine = object()
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "configured-app.db"

            @asynccontextmanager
            async def application_lifecycle(application):
                events.append("parent.start")
                application.state.config = SimpleNamespace(app_db=path)
                application.state.docker_engine = engine
                try:
                    yield {"parent_value": "preserved"}
                finally:
                    self.assertFalse(instances[0].running)
                    self.assertFalse(hasattr(application.state, "navigation_identity_monitor"))
                    events.append("parent.stop")

            application = FastAPI(lifespan=application_lifecycle)
            application.include_router(router)
            with patch("app.api.navigation_identity.NavigationIdentityMonitor", recording_monitor(events, instances)):
                async with application.router.lifespan_context(application) as state:
                    events.append("business")
                    self.assertEqual(state, {"parent_value": "preserved"})
                    self.assertIs(instances[0].engine, engine)
                    self.assertEqual(instances[0].database_path, path)
                    self.assertFalse(hasattr(application.state, "module_registry"))
                    self.assertIs(application.state.navigation_identity_monitor, instances[0])

        self.assertEqual(events, ["parent.start", "monitor.construct", "monitor.start", "business", "monitor.stop", "parent.stop"])
        self.assertEqual((instances[0].start_count, instances[0].stop_count), (1, 1))

    async def test_router_can_run_with_preinitialized_state_and_no_custom_parent_lifespan(self):
        events, instances = [], []
        application = FastAPI()
        application.state.docker_engine = object()
        application.state.config = SimpleNamespace(app_db=Path("/unused/preinitialized.db"))
        application.include_router(router)
        with patch("app.api.navigation_identity.NavigationIdentityMonitor", recording_monitor(events, instances)):
            async with application.router.lifespan_context(application):
                self.assertTrue(instances[0].running)
        self.assertEqual(events, ["monitor.construct", "monitor.start", "monitor.stop"])

    async def test_existing_registry_owned_monitor_is_not_started_or_stopped_twice(self):
        events, instances = [], []
        monitor_type = recording_monitor(events, instances)
        existing = monitor_type(object(), Path("/unused/registry-owned.db"))

        @asynccontextmanager
        async def registry_lifecycle(application):
            application.state.navigation_identity_monitor = existing
            await existing.start()
            try:
                yield
            finally:
                self.assertIs(application.state.navigation_identity_monitor, existing)
                await existing.stop()

        application = FastAPI(lifespan=registry_lifecycle)
        application.include_router(router)
        with patch("app.api.navigation_identity.NavigationIdentityMonitor", side_effect=AssertionError("A second worker must not be constructed")):
            async with application.router.lifespan_context(application):
                self.assertIs(application.state.navigation_identity_monitor, existing)
                self.assertEqual((existing.start_count, existing.stop_count), (1, 0))
        self.assertEqual((existing.start_count, existing.stop_count), (1, 1))
        self.assertIs(application.state.navigation_identity_monitor, existing)

    async def test_business_exception_cleans_monitor_before_parent_shutdown(self):
        events, instances = [], []

        @asynccontextmanager
        async def parent(application):
            application.state.docker_engine = object()
            application.state.config = SimpleNamespace(app_db=Path("/unused/business-error.db"))
            try:
                yield
            finally:
                events.append("parent.stop")

        application = FastAPI(lifespan=parent)
        application.include_router(router)
        with patch("app.api.navigation_identity.NavigationIdentityMonitor", recording_monitor(events, instances)):
            with self.assertRaisesRegex(RuntimeError, "business failed"):
                async with application.router.lifespan_context(application):
                    raise RuntimeError("business failed")
        self.assertEqual(events[-2:], ["monitor.stop", "parent.stop"])
        self.assertEqual(instances[0].stop_count, 1)
        self.assertFalse(hasattr(application.state, "navigation_identity_monitor"))

    async def test_repeated_lifespan_creates_a_fresh_worker(self):
        events, instances = [], []
        application = FastAPI()
        application.state.docker_engine = object()
        application.state.config = SimpleNamespace(app_db=Path("/unused/restarted.db"))
        application.include_router(router)
        with patch("app.api.navigation_identity.NavigationIdentityMonitor", recording_monitor(events, instances)):
            for index in range(2):
                async with application.router.lifespan_context(application):
                    self.assertIs(application.state.navigation_identity_monitor, instances[index])
                    self.assertTrue(instances[index].running)
                self.assertFalse(hasattr(application.state, "navigation_identity_monitor"))
        self.assertEqual(len(instances), 2)
        self.assertIsNot(instances[0], instances[1])
        self.assertEqual([(value.start_count, value.stop_count) for value in instances], [(1, 1), (1, 1)])

    async def test_start_failure_still_cleans_state_and_exits_parent(self):
        events, instances = [], []

        @asynccontextmanager
        async def parent(application):
            application.state.config = SimpleNamespace(app_db=Path("/unused/start-error.db"))
            try:
                yield
            finally:
                events.append("parent.stop")

        application = FastAPI(lifespan=parent)
        application.include_router(router)
        with patch("app.api.navigation_identity.NavigationIdentityMonitor", recording_monitor(events, instances, fail_start=True)):
            with self.assertRaisesRegex(RuntimeError, "monitor start failed"):
                async with application.router.lifespan_context(application):
                    self.fail("The failed startup must not enter the business context")
        self.assertEqual(events[-2:], ["monitor.stop", "parent.stop"])
        self.assertFalse(hasattr(application.state, "navigation_identity_monitor"))

    async def test_stop_failure_does_not_retain_stale_monitor_state(self):
        events, instances = [], []
        application = FastAPI()
        application.state.config = SimpleNamespace(app_db=Path("/unused/stop-error.db"))
        application.include_router(router)
        with patch("app.api.navigation_identity.NavigationIdentityMonitor", recording_monitor(events, instances, fail_stop=True)):
            with self.assertRaisesRegex(RuntimeError, "monitor stop failed"):
                async with application.router.lifespan_context(application):
                    pass
        self.assertFalse(hasattr(application.state, "navigation_identity_monitor"))

    async def test_disabled_engine_does_not_create_database_or_data_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            database_path = Path(temp) / "not-created" / "app.db"

            @asynccontextmanager
            async def parent(application):
                application.state.config = SimpleNamespace(app_db=database_path)
                application.state.docker_engine = SimpleNamespace(enabled=False)
                yield

            application = FastAPI(lifespan=parent)
            application.include_router(router)
            async with application.router.lifespan_context(application):
                monitor = application.state.navigation_identity_monitor
                self.assertIsInstance(monitor, NavigationIdentityMonitor)
                self.assertEqual(monitor.healthcheck()["state"], "disabled")
                self.assertFalse(monitor.healthcheck()["running"])
                self.assertFalse(database_path.parent.exists())
            self.assertFalse(database_path.parent.exists())
            self.assertFalse(hasattr(application.state, "navigation_identity_monitor"))

    async def test_missing_engine_is_disabled_without_touching_database(self):
        with tempfile.TemporaryDirectory() as temp:
            database_path = Path(temp) / "not-created" / "app.db"
            application = FastAPI()
            application.state.config = SimpleNamespace(app_db=database_path)
            application.include_router(router)
            async with application.router.lifespan_context(application):
                self.assertEqual(application.state.navigation_identity_monitor.healthcheck()["state"], "disabled")
            self.assertFalse(database_path.parent.exists())

    async def test_real_worker_reconciles_recreated_container_and_preserves_card_data(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "app.db"
            navigation = NavigationStore(path)
            group = navigation.create_group("Media")
            card = navigation.create_card({
                "card_type": "container", "node_id": "local", "container_id": OLD_ID,
                "title": "My Emby", "group_id": group["group_id"], "icon_ref": "builtin:emby",
                "internal_url": "http://192.168.10.5:18096", "external_url": "https://media.example.com",
                "manual_lock": True, "hidden": True, "sort_order": 7,
                "desktop_layout": {"x": 3, "width": 4}, "mobile_layout": {"y": 2, "height": 3},
                "settings": {"custom": "keep-this"},
            })
            with sqlite3.connect(path) as conn:
                conn.execute("CREATE TABLE navigation_lucky_mappings(card_id TEXT PRIMARY KEY, rule_key TEXT)")
                conn.execute("INSERT INTO navigation_lucky_mappings VALUES(?, ?)", (card["card_id"], "media-rule"))
            engine = InventoryFixture([container()])
            parent_closed = []

            @asynccontextmanager
            async def parent(application):
                application.state.config = SimpleNamespace(app_db=path)
                application.state.docker_engine = engine
                try:
                    yield
                finally:
                    self.assertFalse(monitor.healthcheck()["running"])
                    parent_closed.append(True)

            application = FastAPI(lifespan=parent)
            application.include_router(router)
            async with application.router.lifespan_context(application):
                monitor = application.state.navigation_identity_monitor
                self.assertIsInstance(monitor, NavigationIdentityMonitor)
                # Accelerate only the test interval on the actual started worker.
                # The production constructor's 15-second lower bound is unchanged.
                monitor.interval_seconds = 0.01
                identities = NavigationIdentityStore(path)
                await wait_until(lambda: identities.get_by_card(card["card_id"]) is not None)
                self.assertEqual(identities.get_by_card(card["card_id"])["current_container_id"], OLD_ID)
                engine.replace([container(NEW_ID, tag="4.9")])
                await wait_until(lambda: navigation.get_card(card["card_id"])["container_id"] == NEW_ID)
                self.assertTrue(monitor.healthcheck()["running"])
                after = navigation.get_card(card["card_id"])
                for key, value in card.items():
                    if key not in {"container_id", "updated_at"}:
                        self.assertEqual(after[key], value, key)
                with sqlite3.connect(path) as conn:
                    self.assertEqual(conn.execute("SELECT rule_key FROM navigation_lucky_mappings WHERE card_id=?", (card["card_id"],)).fetchone()[0], "media-rule")
                self.assertEqual(len(identities.list_history(card["card_id"])), 1)
            self.assertEqual(parent_closed, [True])
            self.assertFalse(monitor.healthcheck()["running"])
            self.assertFalse(hasattr(application.state, "navigation_identity_monitor"))
            self.assertGreaterEqual(engine.calls, 2)

    async def test_real_worker_stops_when_business_context_raises(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "app.db"
            application = FastAPI()
            application.state.config = SimpleNamespace(app_db=path)
            application.state.docker_engine = InventoryFixture([])
            application.include_router(router)
            with self.assertRaisesRegex(RuntimeError, "application failure"):
                async with application.router.lifespan_context(application):
                    monitor = application.state.navigation_identity_monitor
                    self.assertIsInstance(monitor, NavigationIdentityMonitor)
                    await wait_until(lambda: monitor.healthcheck()["last_scan_at"] > 0)
                    raise RuntimeError("application failure")
            self.assertFalse(monitor.healthcheck()["running"])
            self.assertFalse(hasattr(application.state, "navigation_identity_monitor"))


if __name__ == "__main__":
    unittest.main()
