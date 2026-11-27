from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from app.services.navigation_identity_monitor import NavigationIdentityMonitor


class FakeEngine:
    enabled = True

    def list_containers(self, limit=200):
        return {"items": [], "truncated": False, "limit": limit}


class DisabledEngine:
    enabled = False


class NavigationIdentityMonitorTests(unittest.TestCase):
    def test_disabled_docker_engine_does_not_start_background_worker(self):
        with tempfile.TemporaryDirectory() as temp:
            monitor = NavigationIdentityMonitor(DisabledEngine(), Path(temp) / "app.db", interval_seconds=1)
            asyncio.run(monitor.start())
            state = monitor.healthcheck()
            self.assertEqual(state["state"], "disabled")
            self.assertFalse(state["running"])

    def test_monitor_reconciles_inventory_and_stops_cleanly(self):
        async def scenario(path):
            monitor = NavigationIdentityMonitor(FakeEngine(), path, interval_seconds=15)
            await monitor.start()
            await asyncio.sleep(0.05)
            state_during = monitor.healthcheck()
            await monitor.stop()
            return state_during, monitor.healthcheck()

        with tempfile.TemporaryDirectory() as temp:
            during, after = asyncio.run(scenario(Path(temp) / "app.db"))
            self.assertTrue(during["running"])
            self.assertGreater(during["last_scan_at"], 0)
            self.assertEqual(during["last_result"]["count"], 0)
            self.assertFalse(after["running"])
            self.assertEqual(after["state"], "stopped")

    def test_interval_is_bounded(self):
        with tempfile.TemporaryDirectory() as temp:
            monitor = NavigationIdentityMonitor(FakeEngine(), Path(temp) / "app.db", interval_seconds=1)
            self.assertEqual(monitor.interval_seconds, 15)
            monitor = NavigationIdentityMonitor(FakeEngine(), Path(temp) / "app2.db", interval_seconds=99999)
            self.assertEqual(monitor.interval_seconds, 600)


if __name__ == "__main__":
    unittest.main()
