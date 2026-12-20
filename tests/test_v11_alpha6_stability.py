"""alpha.6: background loops survive a failed round, exporters stay on loopback,
supervisord keeps retrying (EVALUATION.md ST1, B1, ST4, ST5)."""
from __future__ import annotations

import asyncio
import configparser
import logging
import os
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.services.loop_guard import LoopGuard

ROOT = Path(__file__).resolve().parents[1]


class LoopGuardTests(unittest.TestCase):
    def test_logs_each_kind_once_per_interval_and_keeps_the_latest(self):
        clock = [1000.0]
        logger = logging.getLogger("qm.test.loopguard")
        guard = LoopGuard(logger, "Test loop", interval=600, clock=lambda: clock[0])
        with self.assertLogs(logger, level="ERROR") as logs:
            guard.failed(sqlite3.OperationalError("database is locked"))
            guard.failed(sqlite3.OperationalError("database is locked"))
            guard.failed(ValueError("other"))
            clock[0] += 601
            guard.failed(sqlite3.OperationalError("database is locked"))
        self.assertEqual(len(logs.records), 3)
        status = guard.status()
        self.assertEqual(status["failures"], 4)
        self.assertEqual(status["last_error"], "OperationalError: database is locked")
        self.assertEqual(status["last_error_at"], 1601)


class IntegrationPollingTests(unittest.TestCase):
    def test_a_failed_round_does_not_end_polling(self):
        from app.services.integration_engine.manager import IntegrationManager

        with tempfile.TemporaryDirectory() as tmp:
            manager = IntegrationManager(tmp)
            manager.poll_tick = 0.01
            calls = []

            def due(now):
                calls.append(now)
                if len(calls) == 1:
                    raise sqlite3.OperationalError("database is locked")
                if len(calls) >= 3:
                    manager._stop.set()
                return []

            manager._due_instances = due

            async def run():
                await asyncio.wait_for(manager._poll_loop(), timeout=5)

            with self.assertLogs("qnap.integrations", level="ERROR"):
                asyncio.run(run())
            self.assertGreaterEqual(len(calls), 3)
            self.assertEqual(manager.loop_guard.failures, 1)

    def test_due_instances_still_selects_due_work(self):
        from app.services.integration_engine.manager import IntegrationManager

        with tempfile.TemporaryDirectory() as tmp:
            manager = IntegrationManager(tmp)
            store = mock.Mock()
            store.list_instances.return_value = [
                {"instance_id": "a", "poll_interval": 60, "poll_when_hidden": True},
                {"instance_id": "b", "poll_interval": 60, "poll_when_hidden": False},
                {"instance_id": "c", "poll_interval": 60, "poll_when_hidden": True},
            ]
            store.has_visible_viewer.return_value = False
            store.get_snapshot.side_effect = lambda instance_id: {"last_attempt_at": 990 if instance_id == "c" else 0}
            manager.store = store
            self.assertEqual(manager._due_instances(1000), ["a"])


class RemoteNodeMonitorTests(unittest.TestCase):
    def test_a_failed_round_does_not_end_the_monitor(self):
        from app.services.remote_nodes.manager import RemoteNodeManager

        with tempfile.TemporaryDirectory() as tmp:
            manager = RemoteNodeManager(tmp)
            manager.monitor_seconds = 0.01
            calls = []

            def once(now):
                calls.append(now)
                if len(calls) == 1:
                    raise sqlite3.OperationalError("database is locked")
                if len(calls) >= 3:
                    manager._stop.set()

            manager._monitor_once = once

            async def run():
                await asyncio.wait_for(manager._heartbeat_monitor_loop(), timeout=5)

            with self.assertLogs("qnap.remote.nodes", level="ERROR"):
                asyncio.run(run())
            self.assertGreaterEqual(len(calls), 3)
            self.assertEqual(manager.loop_guard.failures, 1)

    def test_monitor_round_marks_silent_agents_offline(self):
        from app.services.remote_nodes.manager import RemoteNodeManager

        with tempfile.TemporaryDirectory() as tmp:
            manager = RemoteNodeManager(tmp)
            store = mock.Mock()
            store.list_nodes.return_value = [{"node_id": "n1", "name": "B", "transport": "agent", "enabled": True,
                                              "revoked_at": None, "last_seen_at": 100, "last_error_code": None}]
            manager.store = store
            manager._housekeeping_at = 10_000
            with mock.patch.object(manager, "notify") as notify, mock.patch.object(manager, "audit"):
                manager._monitor_once(1000)
            store.set_status.assert_called_once_with("n1", "offline", "agent_heartbeat_timeout")
            notify.assert_called_once()


class NotificationWorkerTests(unittest.TestCase):
    def test_send_failures_are_logged_and_reported(self):
        from app.services.notification_manager import NotificationManager

        with tempfile.TemporaryDirectory() as tmp:
            service = NotificationManager(Path(tmp) / "app.db", tmp)
            service.worker_seconds = 0.01
            calls = []

            async def dispatch(limit):
                calls.append(limit)
                if len(calls) == 1:
                    raise sqlite3.OperationalError("database is locked")
                if len(calls) >= 3:
                    raise asyncio.CancelledError()

            service.dispatch_pending = dispatch

            async def run():
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(service._worker(), timeout=5)

            with self.assertLogs("qnap.notifications", level="ERROR"):
                asyncio.run(run())
            self.assertEqual(service.loop_guard.status()["failures"], 1)
            self.assertIn("database is locked", service.loop_guard.status()["last_error"])

    def test_status_endpoint_reports_the_sender(self):
        source = (ROOT / "app/api/notifications.py").read_text(encoding="utf-8")
        self.assertIn('"sender": guard.status()', source)
        page = (ROOT / "frontend/src/admin/pages/NotificationsPage.vue").read_text(encoding="utf-8")
        self.assertIn("senderFailing", page)


class ExporterBindTests(unittest.TestCase):
    EXPORTERS = ("qnap-fan-exporter", "qnap-process-exporter", "qnap-realtime-exporter")

    def test_python_exporters_listen_on_loopback_unless_told_otherwise(self):
        for name in self.EXPORTERS:
            source = (ROOT / "exporters" / name / f"{name}.py").read_text(encoding="utf-8")
            self.assertIn('BIND = os.environ.get("QNAP_EXPORTER_BIND", "127.0.0.1")', source, name)
            self.assertNotIn('"0.0.0.0", PORT', source, name)
            self.assertIn("ThreadingHTTPServer((BIND, PORT), handler)", source, name)


class SupervisorTests(unittest.TestCase):
    def test_programs_keep_retrying_instead_of_giving_up(self):
        parser = configparser.ConfigParser(interpolation=None, strict=False)
        parser.read(ROOT / "config/supervisord.conf", encoding="utf-8")
        programs = [section for section in parser.sections() if section.startswith("program:")]
        self.assertGreaterEqual(len(programs), 2)
        for section in programs:
            self.assertGreaterEqual(parser.getint(section, "startsecs"), 5, section)
            self.assertGreaterEqual(parser.getint(section, "startretries"), 1000, section)
            self.assertEqual(parser.get(section, "autorestart"), "true", section)


if __name__ == "__main__":
    unittest.main()
