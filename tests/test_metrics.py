import tempfile
import time
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
