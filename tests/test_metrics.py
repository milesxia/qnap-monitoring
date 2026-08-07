import tempfile
import time
import unittest
from pathlib import Path

from app.collectors.manager import CollectorManager
from app.metrics import MetricSample, parse_prometheus_text
from app.storage.metrics_db import MetricsDB


class ParserTests(unittest.TestCase):
    def test_parse_labels_and_values(self):
        text = '''
# HELP demo test
demo_metric{cpu="total",name="QNAP NAS"} 12.5
demo_plain 7
bad_metric NaN
'''
        rows = parse_prometheus_text(text)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].name, "demo_metric")
        self.assertEqual(rows[0].labels["cpu"], "total")
        self.assertEqual(rows[0].value, 12.5)


class MetricsDBTests(unittest.TestCase):
    def test_write_and_query(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = MetricsDB(Path(tmp) / "metrics.db", raw_retention_hours=24, retention_days=30)
            now = int(time.time())
            for offset, value in [(0, 10.0), (5, 20.0), (10, 30.0)]:
                db.write_batch([MetricSample("qnap_host_cpu_usage_percent", {"cpu": "total"}, value)], now + offset)
            points = db.query("qnap_host_cpu_usage_percent", now - 1, now + 20, {"cpu": "total"})
            self.assertTrue(points)
            values = [row["avg_value"] for row in points]
            self.assertGreater(max(values), 0)

    def test_query_series_keeps_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = MetricsDB(Path(tmp) / "metrics.db", raw_retention_hours=24, retention_days=30)
            now = int(time.time())
            db.write_batch(
                [
                    MetricSample("qnap_disk_temperature_celsius", {"disk_id": "1", "disk_model": "Disk A"}, 34),
                    MetricSample("qnap_disk_temperature_celsius", {"disk_id": "2", "disk_model": "Disk B"}, 38),
                ],
                now,
            )
            rows = db.query_series("qnap_disk_temperature_celsius", now - 1, now + 1)
            self.assertEqual(len(rows), 2)
            self.assertEqual({row["labels"]["disk_id"] for row in rows}, {"1", "2"})
            self.assertTrue(all(row["points"] for row in rows))


class PcieRateTests(unittest.TestCase):
    def test_v817_counter_sources_are_transformed_not_replaced(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = MetricsDB(Path(tmp) / "metrics.db", raw_retention_hours=24, retention_days=30)
            manager = CollectorManager(db, lambda: "lite")
            labels = {"is_expansion": "1", "slot": "PCIe 1", "interface": "eth1"}
            first = [MetricSample("qnap_pcie_nic_receive_bytes_total", labels, 1000)]
            second = [MetricSample("qnap_pcie_nic_receive_bytes_total", labels, 2500)]
            self.assertEqual(manager._derive_pcie_rates(first, 10.0), [])
            derived = manager._derive_pcie_rates(second, 20.0)
            self.assertEqual(len(derived), 1)
            self.assertEqual(derived[0].name, "qnap_pcie_nic_receive_bits_per_second")
            self.assertAlmostEqual(derived[0].value, 1200.0)
            self.assertEqual(derived[0].labels["interface"], "eth1")


class V817ParitySummaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_summary_uses_legacy_memory_and_storage_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = MetricsDB(Path(tmp) / "metrics.db", raw_retention_hours=24, retention_days=30)
            manager = CollectorManager(db, lambda: "lite")
            rows = [
                MetricSample("qnap_host_cpu_usage_percent", {"cpu": "total", "source": "proc"}, 22.5),
                MetricSample("qnap_host_memory_used_percent", {"platform": "qts", "mode": "qts"}, 41.25),
                MetricSample("qnap_host_memory_used", {"platform": "qts", "mode": "qts"}, 4_000_000_000),
                MetricSample("qnap_host_memory_available", {"platform": "qts", "mode": "qts"}, 6_000_000_000),
                MetricSample("qnap_host_memory_total", {"platform": "qts", "mode": "qts"}, 10_000_000_000),
                MetricSample("qnap_shared_folder_summary_total_bytes", {"volume": "all"}, 20_000_000_000),
                MetricSample("qnap_shared_folder_summary_used_bytes", {"volume": "all"}, 8_000_000_000),
                MetricSample("qnap_shared_folder_summary_free_bytes", {"volume": "all"}, 12_000_000_000),
                MetricSample("qnap_shared_folder_summary_used_percent", {"volume": "all"}, 40),
                MetricSample("qnap_shared_folder_summary_share_count", {"volume": "all"}, 2),
                MetricSample("qnap_shared_folder_usage_size_bytes", {"share": "Public", "path": "/share/CACHEDEV1_DATA/Public", "included": "yes", "scan_state": "normal"}, 2_000_000_000),
                MetricSample("qnap_disk_inventory_capacity_bytes", {"disk_id": "1", "disk_model": "MODEL", "status": "0"}, 12_000_000_000),
                MetricSample("qnap_process_cpu_percent", {"pid": "101", "process": "demo", "user": "admin", "state": "运行", "command": "demo --safe"}, 13.2),
                MetricSample("qnap_process_memory_percent", {"pid": "101", "process": "demo", "user": "admin", "state": "运行", "command": "demo --safe"}, 2.1),
                MetricSample("qnap_process_rss_bytes", {"pid": "101", "process": "demo", "user": "admin", "state": "运行", "command": "demo --safe"}, 123456),
                MetricSample("qnap_process_thread_count", {"pid": "101", "process": "demo", "user": "admin", "state": "运行", "command": "demo --safe"}, 8),
            ]
            manager.latest = {(row.name, tuple(sorted(row.labels.items()))): row for row in rows}
            summary = await manager.summary()

            self.assertEqual(summary["memory_percent"], 41.25)
            self.assertEqual(summary["memory_available_bytes"], 6_000_000_000)
            self.assertEqual(summary["storage_total_bytes"], 20_000_000_000)
            self.assertEqual(summary["storage_used_bytes"], 8_000_000_000)
            self.assertEqual(summary["storage_used_percent"], 40)
            self.assertTrue(summary["storage"]["ready"])
            self.assertEqual(summary["shared_folders"][0]["share"], "Public")
            self.assertEqual(summary["disk_inventory"][0]["disk_id"], "1")
            self.assertEqual(summary["processes"][0]["rss_bytes"], 123456)
            self.assertEqual(summary["processes"][0]["thread_count"], 8)


if __name__ == "__main__":
    unittest.main()
