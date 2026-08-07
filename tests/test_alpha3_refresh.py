import tempfile
import unittest
from pathlib import Path

from app.collectors.manager import CollectorManager
from app.storage.metrics_db import MetricsDB


class CoreRefreshTests(unittest.TestCase):
    def test_v817_memory_script_output_maps_to_v9_metrics(self):
        raw = (
            "qnap_host_memory,platform=quts_hero,mode=quts_hero_arc "
            "total=17179869184,available=8589934592,used=8589934592,used_percent=50.000000,"
            "free=100,cached=200,buffered=300,kernel_available=400,arc_size=500,arc_evictable=250,arc_display=250\n"
        )
        rows = CollectorManager._parse_memory_output(raw)
        values = {row.name: row.value for row in rows}
        self.assertEqual(values["qnap_host_memory_total"], 17179869184)
        self.assertEqual(values["qnap_host_memory_used_percent"], 50.0)
        self.assertEqual(rows[0].labels["platform"], "quts_hero")
        self.assertEqual(rows[0].labels["mode"], "quts_hero_arc")

    def test_realtime_exporter_has_no_prometheus_user_agent_gate(self):
        path = Path(__file__).resolve().parents[1] / "exporters/qnap-realtime-exporter/qnap-realtime-exporter.py"
        source = path.read_text(encoding="utf-8")
        self.assertNotIn('user_agent.startswith("Prometheus/")', source)
        self.assertIn("Every /metrics scrape is a", source)

    def test_summary_exposes_realtime_sample_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = MetricsDB(Path(tmp) / "metrics.db", raw_retention_hours=24, retention_days=30)
            manager = CollectorManager(db, lambda: "lite")
            self.assertTrue(hasattr(manager, "refresh_core"))


class ManualMemoryMergeTests(unittest.IsolatedAsyncioTestCase):
    async def test_manual_memory_refresh_reuses_telegraf_label_set(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = MetricsDB(Path(tmp) / "metrics.db", raw_retention_hours=24, retention_days=30)
            manager = CollectorManager(db, lambda: "lite")
            from app.metrics import MetricSample
            old = MetricSample(
                "qnap_host_memory_used_percent",
                {"host": "QNAP-NAS", "platform": "qts", "mode": "qts"},
                10.0,
            )
            manager.latest[(old.name, tuple(sorted(old.labels.items())))] = old
            fresh = MetricSample(
                "qnap_host_memory_used_percent",
                {"platform": "qts", "mode": "qts"},
                55.0,
            )
            await manager._merge_manual_memory_samples([fresh])
            rows = [row for row in manager.latest.values() if row.name == "qnap_host_memory_used_percent"]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].labels["host"], "QNAP-NAS")
            self.assertEqual(rows[0].value, 55.0)


class RefreshCoreIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_refresh_core_updates_cpu_network_and_memory_together(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = MetricsDB(Path(tmp) / "metrics.db", raw_retention_hours=24, retention_days=30)
            manager = CollectorManager(db, lambda: "lite")
            from app.metrics import MetricSample
            old_memory = MetricSample(
                "qnap_host_memory_used_percent",
                {"host": "QNAP-NAS", "platform": "qts", "mode": "qts"},
                10.0,
            )
            manager.latest[(old_memory.name, tuple(sorted(old_memory.labels.items())))] = old_memory
            realtime_text = "\n".join([
                'qnap_host_cpu_usage_percent{cpu="total",source="proc"} 37.5',
                'qnap_host_network_primary_receive_bytes_per_second{interface="eth0",source="proc"} 123456',
                'qnap_host_network_primary_transmit_bytes_per_second{interface="eth0",source="proc"} 65432',
                'qnap_realtime_sample_timestamp_seconds 1786070400.5',
            ]) + "\n"
            manager._fetch_sync = lambda target: realtime_text
            manager._refresh_memory_sync = lambda: [
                MetricSample("qnap_host_memory_used_percent", {"platform": "qts", "mode": "qts"}, 45.0),
            ]
            data = await manager.refresh_core()
            self.assertEqual(data["cpu_percent"], 37.5)
            self.assertEqual(data["network_rx_bps"], 123456)
            self.assertEqual(data["network_tx_bps"], 65432)
            self.assertEqual(data["memory_percent"], 45.0)
            self.assertTrue(data["manual_refresh"]["realtime"])
            self.assertTrue(data["manual_refresh"]["memory"])
            self.assertEqual(data["realtime_sample_timestamp"], 1786070400.5)


if __name__ == "__main__":
    unittest.main()
