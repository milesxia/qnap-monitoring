import asyncio
import importlib.util
import tempfile
import unittest
from pathlib import Path

from app.collectors.manager import CollectorManager
from app.metrics import MetricSample
from app.storage.metrics_db import MetricsDB


ROOT = Path(__file__).resolve().parents[1]
EXPORTER_PATH = ROOT / "exporters/qnap-realtime-exporter/qnap-realtime-exporter.py"
SPEC = importlib.util.spec_from_file_location("qnap_realtime_exporter_alpha5", EXPORTER_PATH)
EXPORTER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(EXPORTER)


class NetworkTopologyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.sys_root = root / "sys"
        self.proc_root = root / "proc"
        (self.sys_root / "class/net").mkdir(parents=True)
        (self.proc_root / "net/bonding").mkdir(parents=True)
        self.old_sys_root = EXPORTER.SYS_ROOT
        self.old_proc_root = EXPORTER.PROC_ROOT
        EXPORTER.SYS_ROOT = str(self.sys_root)
        EXPORTER.PROC_ROOT = str(self.proc_root)

    def tearDown(self):
        EXPORTER.SYS_ROOT = self.old_sys_root
        EXPORTER.PROC_ROOT = self.old_proc_root
        self.tmp.cleanup()

    def add_interface(self, name, kind, state="up", speed=2500, carrier="1"):
        path = self.sys_root / "class/net" / name
        path.mkdir(parents=True)
        (path / "operstate").write_text(state, encoding="utf-8")
        (path / "speed").write_text(str(speed), encoding="utf-8")
        (path / "carrier").write_text(carrier, encoding="utf-8")
        if kind == "physical":
            (path / "device").mkdir()
        elif kind == "bond":
            (path / "bonding").mkdir()
        elif kind == "bridge":
            (path / "bridge").mkdir()
            (path / "brif").mkdir()
        return path

    def test_qvs_route_resolves_to_active_bond(self):
        qvs = self.add_interface("qvs0", "bridge")
        bond = self.add_interface("bond0", "bond")
        self.add_interface("eth0", "physical")
        self.add_interface("eth1", "physical")
        (bond / "bonding/slaves").write_text("eth0 eth1\n", encoding="utf-8")
        (bond / "bonding/mode").write_text("802.3ad 4\n", encoding="utf-8")
        (qvs / "brif/bond0").touch()

        old = {
            "network": {"qvs0": (1000, 1000), "bond0": (1000, 1000), "eth0": (600, 700), "eth1": (400, 300)},
        }
        current = {
            "network": {"qvs0": (6000, 7000), "bond0": (5600, 6800), "eth0": (2600, 4000), "eth1": (3000, 2800)},
            "namespace_source": "host_pid1",
            "primary": "qvs0",
        }

        selected, selection = EXPORTER._select_main_network_interface(old, current, 1.0)
        self.assertEqual(selected, "bond0")
        self.assertEqual(selection, "link_aggregation")

        payload = "\n".join(EXPORTER.network_lines(old, current, 1.0))
        self.assertIn('qnap_host_network_primary_receive_bytes_per_second{interface="bond0"', payload)
        self.assertIn('selection="link_aggregation"', payload)
        self.assertIn('members="eth0,eth1"', payload)
        self.assertIn('bond_mode="802.3ad 4"', payload)

    def test_qvs_without_bond_uses_connected_physical_path(self):
        qvs = self.add_interface("qvs0", "bridge")
        self.add_interface("eth0", "physical", state="down", carrier="0")
        self.add_interface("eth1", "physical", state="up", carrier="1")
        (qvs / "brif/eth0").touch()
        (qvs / "brif/eth1").touch()

        old = {"network": {"qvs0": (100, 100), "eth0": (10, 10), "eth1": (90, 90)}}
        current = {
            "network": {"qvs0": (500, 500), "eth0": (10, 10), "eth1": (490, 490)},
            "namespace_source": "host_pid1",
            "primary": "qvs0",
        }

        selected, selection = EXPORTER._select_main_network_interface(old, current, 1.0)
        self.assertEqual(selected, "eth1")
        self.assertEqual(selection, "physical_adapter")


class DynamicNetworkReplacementTests(unittest.IsolatedAsyncioTestCase):
    async def test_switching_primary_drops_stale_eth0_but_keeps_cpu(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = CollectorManager(MetricsDB(Path(tmp) / "metrics.db", 24, 30), lambda: "lite")
            cpu = MetricSample("qnap_host_cpu_usage_percent", {"cpu": "total"}, 18.0)
            old_rx = MetricSample("qnap_host_network_primary_receive_bytes_per_second", {"interface": "eth0", "selection": "physical_adapter"}, 1000.0)
            old_info = MetricSample("qnap_host_network_primary_info", {"interface": "eth0", "interface_type": "physical", "selection": "physical_adapter"}, 1.0)
            manager.latest = {
                (row.name, tuple(sorted(row.labels.items()))): row
                for row in (cpu, old_rx, old_info)
            }

            new_samples = [
                MetricSample("qnap_host_network_primary_receive_bytes_per_second", {"interface": "bond0", "selection": "link_aggregation"}, 5000.0),
                MetricSample("qnap_host_network_primary_transmit_bytes_per_second", {"interface": "bond0", "selection": "link_aggregation"}, 12000.0),
                MetricSample("qnap_host_network_primary_speed_mbps", {"interface": "bond0", "selection": "link_aggregation"}, 2500.0),
                MetricSample("qnap_host_network_primary_counter_available", {"interface": "bond0", "selection": "link_aggregation"}, 1.0),
                MetricSample("qnap_host_network_primary_info", {"interface": "bond0", "interface_type": "bond", "selection": "link_aggregation", "members": "eth0,eth1", "member_count": "2", "active_member_count": "2", "bond_mode": "802.3ad 4"}, 1.0),
            ]
            await manager._merge_samples(new_samples, replace_network=True)

            self.assertTrue(any(item.name == "qnap_host_cpu_usage_percent" for item in manager.latest.values()))
            self.assertFalse(any(item.labels.get("interface") == "eth0" and item.name.startswith("qnap_host_network_primary_") for item in manager.latest.values()))
            summary = await manager.summary()
            self.assertEqual(summary["network"]["interface"], "bond0")
            self.assertTrue(summary["network"]["is_aggregated"])
            self.assertEqual(summary["network_rx_bps"], 5000.0)
            self.assertEqual(summary["network_tx_bps"], 12000.0)


if __name__ == "__main__":
    unittest.main()
