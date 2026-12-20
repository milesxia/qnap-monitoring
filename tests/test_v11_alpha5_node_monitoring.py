"""Remote node CPU, memory, disk and network; node monitor cards; Agent credential reminders."""
from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from app.services.remote_nodes.manager import RemoteNodeManager
from app.services.remote_nodes.metrics import HostSampler, parse_df, parse_proc, raw_from_agent, summary

ROOT = Path(__file__).resolve().parents[1]

PROC = """cpu  100 0 100 700 100 0 0 0 0 0
cpu0 50 0 50 350 50 0 0 0 0 0
MemTotal:        8000000 kB
MemFree:         1000000 kB
MemAvailable:    6000000 kB
0.52 0.40 0.31 2/345 6789
Inter-|   Receive                                                |  Transmit
 face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets errs drop fifo colls carrier compressed
    lo: 999999 10 0 0 0 0 0 0 999999 10 0 0 0 0 0 0
  eth0: 1000 10 0 0 0 0 0 0 2000 10 0 0 0 0 0 0
  eth1: 3000 10 0 0 0 0 0 0 4000 10 0 0 0 0 0 0
docker0: 50000 10 0 0 0 0 0 0 50000 10 0 0 0 0 0 0
"""
DF = "Filesystem 1024-blocks Used Available Capacity Mounted on\n/dev/md0 1000 250 750 25% /share\n"


class FakeSettings:
    def __init__(self):
        self.values = {}

    def get_setting(self, key, default=""):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = value


class FakeNotifications:
    def __init__(self):
        self.events = []
        self.store = SimpleNamespace(enqueue_event=lambda event_type, payload: self.events.append((event_type, payload)))

    def ensure_worker(self):
        pass


class ParsingTests(unittest.TestCase):
    def test_proc_and_df(self):
        raw = parse_proc(PROC)
        self.assertEqual(raw["cpu_times"], (1000, 800))
        self.assertEqual((raw["mem_total"], raw["mem_available"]), (8000000 * 1024, 6000000 * 1024))
        self.assertEqual(raw["load1"], 0.52)
        self.assertEqual(raw["traffic"], (4000, 6000), "physical links only")
        bonded = parse_proc(PROC + "  bond0: 7000 1 0 0 0 0 0 0 9000 1 0 0 0 0 0 0\n")
        self.assertEqual(bonded["traffic"], (7000, 9000), "a bond replaces its member ports")
        self.assertEqual(parse_df(DF), (1000 * 1024, 250 * 1024))
        self.assertIsNone(parse_df("nonsense"))

    def test_rates_and_cpu_come_from_two_samples(self):
        sampler = HostSampler()
        first = sampler.sample("n", {**parse_proc(PROC), "disk": (1000, 250)}, at=100)
        self.assertIsNone(first["cpu"])
        self.assertEqual(first["mem_used"], 2000000 * 1024)
        later = PROC.replace("cpu  100 0 100 700 100", "cpu  200 0 200 1300 100").replace("eth0: 1000", "eth0: 11000")
        second = sampler.sample("n", parse_proc(later), at=110)
        self.assertEqual(second["cpu"], 25.0)
        self.assertEqual(second["rx_rate"], 1000.0)
        reboot = sampler.sample("n", parse_proc(PROC.replace("eth0: 1000", "eth0: 10")), at=120)
        self.assertIsNone(reboot["rx_rate"], "counters that went backwards are ignored")
        brief = summary([first, second, reboot])
        self.assertEqual(brief["cpu"], 25.0)
        self.assertEqual(brief["mem_percent"], 25.0)

    def test_agent_telemetry(self):
        raw = raw_from_agent({"memory": {"MemTotal": 100, "MemAvailable": 40}, "load_average": [1.5, 1, 1],
                              "cpu_times": [1000, 800], "network": {"eth0": {"rx_bytes": 5, "tx_bytes": 6}},
                              "disk": [{"path": "/share", "total": 10, "used": 3}]})
        self.assertEqual((raw["cpu_times"], raw["load1"], raw["traffic"], raw["disk"]), ((1000, 800), 1.5, (5, 6), (10, 3)))
        self.assertIsNone(raw_from_agent({})["cpu_times"])
        source = (ROOT / "remote-agent/agent.py").read_text(encoding="utf-8")
        self.assertIn('result["cpu_times"]', source)


class ManagerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.settings = FakeSettings()
        self.notifications = FakeNotifications()
        self.app = SimpleNamespace(state=SimpleNamespace(app_db=self.settings, notification_manager=self.notifications))
        self.manager = RemoteNodeManager(self.tmp.name, app=self.app)
        self.manager.audit = lambda **kwargs: None
        store = self.manager.store
        enrollment = store.create_enrollment("Office NAS", "admin", 900)
        self.node = store.consume_enrollment(enrollment["token"], hostname="office", platform="linux", architecture="x86_64",
                                             version="1.1.0", capabilities=["docker.list"], telemetry={})["node_id"]

    def tearDown(self):
        self.tmp.cleanup()

    def heartbeat(self, telemetry):
        return self.manager.agent_heartbeat(self.node, {"version": "1.1.0", "telemetry": telemetry})

    def test_heartbeats_build_history(self):
        base = {"memory": {"MemTotal": 1000, "MemAvailable": 250}, "cpu_times": [1000, 800], "disk": [{"total": 100, "used": 50}]}
        with mock.patch("app.services.remote_nodes.metrics.time.time", return_value=1_000_000):
            self.heartbeat(base)
        with mock.patch("app.services.remote_nodes.metrics.time.time", return_value=1_000_030):
            self.heartbeat({**base, "cpu_times": [2000, 1500]})
        with mock.patch("app.services.remote_nodes.metrics.time.time", return_value=1_000_040):
            self.heartbeat(base)  # too soon after the last stored sample
        points = self.manager.store.metrics(self.node, 0)
        self.assertEqual([point["at"] for point in points], [1_000_000, 1_000_030])
        self.assertEqual(points[1]["cpu"], 30.0)
        with mock.patch("app.services.remote_nodes.manager.time.time", return_value=1_000_100):
            answer = self.manager.node_metrics(self.node, hours=1)
        self.assertEqual(answer["latest"]["mem_percent"], 75.0)
        self.assertEqual(answer["latest"]["disk_percent"], 50.0)
        self.assertEqual(self.manager.store.prune_metrics(1_000_010), 1)

    def test_credential_reminders(self):
        self.assertEqual(self.manager.credential_days(), 365)
        node = self.manager.get_node(self.node)
        self.assertEqual(node["credential_age_days"], 0)
        self.assertEqual(node["credential_days_left"], 365)
        self.manager._check_credential_age()
        self.assertEqual(self.notifications.events, [], "nothing to say a year ahead")

        old = int(time.time()) - 355 * 86400
        with self.manager.store.connect() as db:
            db.execute("UPDATE remote_nodes SET agent_secret_rotated_at=? WHERE node_id=?", (old, self.node))
        self.manager._check_credential_age()
        self.manager._check_credential_age()
        self.assertEqual(len(self.notifications.events), 1, "at most one reminder a day")
        event_type, payload = self.notifications.events[0]
        self.assertEqual(event_type, "agent.expiry_warning")
        self.assertEqual(payload["name"], "Office NAS")
        self.assertIn("10 天", payload["message"])

        self.manager.set_credential_days(0)
        self.assertIsNone(self.manager.get_node(self.node)["credential_days_left"])
        with self.assertRaises(Exception):
            self.manager.set_credential_days(30)

        # Rotating the secret restarts the clock.
        self.manager.store.set_pending_agent_secret(self.node, "x" * 48)
        self.manager.store.promote_pending_agent_secret(self.node)
        self.assertEqual(self.manager.get_node(self.node)["credential_age_days"], 0)

    def test_offline_and_back_online_are_notified(self):
        self.manager.store.set_status(self.node, "offline", "agent_heartbeat_timeout")
        self.heartbeat({})
        self.assertEqual(self.notifications.events[-1][0], "agent.online")


class DesktopNodeCardTests(unittest.TestCase):
    def test_node_cards_carry_figures_and_keep_ssh_sampling(self):
        from app.api import desktop as desktop_api
        points = [{"at": 1, "cpu": None, "mem_used": 50, "mem_total": 100, "disk_used": 1, "disk_total": 4, "rx_rate": None, "tx_rate": None},
                  {"at": 31, "cpu": 12.5, "mem_used": 60, "mem_total": 100, "disk_used": 1, "disk_total": 4, "rx_rate": 10.0, "tx_rate": 2.0}]
        manager = mock.Mock()
        manager.get_node.side_effect = lambda node_id: {"name": "Backup NAS", "status": "online", "transport": "ssh"} if node_id == "n1" else (_ for _ in ()).throw(KeyError(node_id))
        manager.store.metrics.return_value = points
        sampler = mock.Mock()
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(remote_node_manager=manager, container_status=sampler)))
        cards = [{"card_id": "c1", "settings": {"node_monitor": {"node_id": "n1"}}},
                 {"card_id": "c2", "settings": {"node_monitor": {"node_id": "gone"}}},
                 {"card_id": "c3", "settings": {}}]
        result = desktop_api._nodes(request, cards)
        self.assertEqual(set(result), {"c1", "c2"})
        self.assertEqual(result["c1"]["latest"]["cpu"], 12.5)
        self.assertEqual(result["c1"]["memory"], [50.0, 60.0])
        self.assertTrue(result["c2"]["missing"])
        sampler.want_node.assert_called_once_with("n1")


if __name__ == "__main__":
    unittest.main()
