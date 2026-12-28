"""Smaller footprint: one Python process for three exporters, and charts loaded on demand."""
from __future__ import annotations

import configparser
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class ExporterMergeTests(unittest.TestCase):
    def test_supervisor_runs_one_python_process_for_the_three_exporters(self):
        config = configparser.ConfigParser()
        config.read(ROOT / "config/supervisord.conf")
        programs = [section.split(":", 1)[1] for section in config.sections() if section.startswith("program:")]
        self.assertIn("qnap-python-exporters", programs)
        for old in ("qnap-realtime-exporter", "qnap-process-exporter", "qnap-fan-exporter"):
            self.assertNotIn(old, programs)
        self.assertIn("qnap-python-exporters.py", config["program:qnap-python-exporters"]["command"])
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("COPY exporters/qnap-python-exporters.py /usr/local/bin/", dockerfile)

    def _run_exporters(self, break_snmp_config=False):
        # alpha.6: the SNMP, host and PCIe exporters (formerly Telegraf) run in the same process.
        tmp_dir = tempfile.TemporaryDirectory()
        tmp = tmp_dir.name
        for path in ("exporters/qnap-realtime-exporter/qnap-realtime-exporter.py", "exporters/qnap-process-exporter/qnap-process-exporter.py",
                     "exporters/qnap-fan-exporter/qnap-fan-exporter.py", "exporters/qnap-metrics-exporter/qnap-metrics-exporter.py",
                     "exporters/qnap-python-exporters.py"):
            (Path(tmp) / Path(path).name).write_bytes((ROOT / path).read_bytes())
        ports = {"QNAP_REALTIME_EXPORTER_PORT": free_port(), "QNAP_PROCESS_EXPORTER_PORT": free_port(), "QNAP_FAN_EXPORTER_PORT": free_port()}
        configs = {}
        for key, rel, default in (("QNAP_SNMP_EXPORTER_CONFIG", "exporters/qnap-exporter/telegraf.conf", ":9273"),
                                  ("QNAP_HOST_EXPORTER_CONFIG", "exporters/qnap-host-exporter/telegraf.conf", ":9274"),
                                  ("QNAP_PCIE_EXPORTER_CONFIG", "exporters/qnap-pcie-exporter/telegraf.conf", ":9275")):
            port = free_port()
            target = Path(tmp) / f"{key}.conf"
            text = (ROOT / rel).read_text(encoding="utf-8").replace(f'listen = "{default}"', f'listen = ":{port}"')
            if break_snmp_config and key == "QNAP_SNMP_EXPORTER_CONFIG":
                text = "[agent\n" + text
            target.write_text(text, encoding="utf-8")
            configs[key] = str(target)
            ports[key] = port
        env = {**os.environ, **{key: str(value) for key, value in ports.items() if key.endswith("_PORT")}, **configs,
               "QNAP_REALTIME_PROC_ROOT": "/proc", "QNAP_REALTIME_SYS_ROOT": "/sys", "QNAP_PROCESS_PROC_ROOT": "/proc",
               "QNAP_FAN_SYS_ROOT": "/sys", "QNAP_FAN_HOST_ROOT": tmp, "NAS_IP": "127.0.0.1", "SNMP_COMMUNITY": 'pub"lic',
               "QNAP_HOSTNAME": "test", "QNAP_SNMP_METRICS_URL": "http://127.0.0.1:1/metrics", "QNAP_PCIE_METRICS_URL": "http://127.0.0.1:1/metrics"}
        process = subprocess.Popen([sys.executable, str(Path(tmp) / "qnap-python-exporters.py")], env=env,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            expected = {key for key in ports if not (break_snmp_config and key == "QNAP_SNMP_EXPORTER_CONFIG")}
            answered = {}
            deadline = time.time() + 15
            while time.time() < deadline and len(answered) < len(expected):
                for key, port in ports.items():
                    if key in answered:
                        continue
                    try:
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=2) as response:
                            answered[key] = response.status
                    except OSError:
                        pass
                time.sleep(0.3)
            time.sleep(1)
            return set(answered), expected, process.poll()
        finally:
            process.kill()
            process.wait(timeout=5)
            tmp_dir.cleanup()

    def test_every_exporter_answers_from_one_process(self):
        # A quote in the SNMP community string must not break anything (alpha.7, R2).
        answered, expected, exit_code = self._run_exporters()
        self.assertEqual(answered, expected)
        self.assertEqual(len(expected), 6)
        self.assertIsNone(exit_code)

    def test_a_broken_exporter_leaves_the_others_running(self):
        # alpha.7 (EVALUATION.md R1): a configuration that cannot be read stops only its own exporter.
        answered, expected, exit_code = self._run_exporters(break_snmp_config=True)
        self.assertEqual(answered, expected)
        self.assertEqual(len(expected), 5)
        self.assertIsNone(exit_code)


class ChartLoadingTests(unittest.TestCase):
    def test_charts_are_a_separate_trimmed_import(self):
        chart = (ROOT / "frontend/src/components/LineChart.vue").read_text(encoding="utf-8")
        self.assertNotIn("from 'echarts'", chart)
        self.assertIn("import('../lib/echarts.js')", chart)
        trimmed = (ROOT / "frontend/src/lib/echarts.js").read_text(encoding="utf-8")
        self.assertIn("from 'echarts/core'", trimmed)
        for part in ("LineChart", "GridComponent", "LegendComponent", "TooltipComponent", "CanvasRenderer"):
            self.assertIn(part, trimmed)


if __name__ == "__main__":
    unittest.main()
