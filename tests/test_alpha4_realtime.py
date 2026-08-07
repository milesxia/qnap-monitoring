from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
EXPORTER = ROOT / "exporters/qnap-realtime-exporter/qnap-realtime-exporter.py"


def load_exporter():
    spec = importlib.util.spec_from_file_location("qnap_realtime_exporter_alpha4", EXPORTER)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load realtime exporter")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Alpha4RealtimeTests(unittest.TestCase):
    def test_cpu_matches_sunpanel_gopsutil_busy_semantics(self):
        module = load_exporter()
        old = {"cpu": {"cpu": [100, 10, 50, 800, 20, 5, 5, 0, 4, 1]}}
        current = {"cpu": {"cpu": [120, 10, 60, 860, 30, 5, 5, 0, 6, 1]}}
        lines = module.cpu_lines(old, current)
        values = {}
        for line in lines:
            name, raw = line.rsplit(" ", 1)
            values[name.split("{")[0]] = float(raw)

        # Delta counters: total raw=102, guest=2 -> gopsutil total=100.
        # busy = total - idle(60) - iowait(10) = 30 => 30%.
        self.assertAlmostEqual(values["qnap_host_cpu_usage_percent"], 30.0, places=4)
        self.assertAlmostEqual(values["qnap_host_cpu_active_percent"], 30.0, places=4)
        self.assertAlmostEqual(values["qnap_host_cpu_iowait_percent"], 10.0, places=4)
        self.assertAlmostEqual(values["qnap_host_cpu_usage_including_iowait_percent"], 40.0, places=4)

    def test_network_prefers_link_aggregation_behind_qnap_switch(self):
        module = load_exporter()
        original_type = module.interface_type
        original_state = module.interface_state
        original_alias = module.interface_alias
        original_speed = module.interface_speed
        try:
            module.interface_type = lambda name: {
                "eth0": "physical",
                "eth1": "physical",
                "bond0": "bond",
                "qvs0": "qnap_switch",
                "veth123": "virtual",
            }.get(name, "virtual")
            module.interface_state = lambda name: "up"
            module.interface_alias = lambda name: name
            module.interface_speed = lambda name: 2500 if name.startswith("eth") else 0

            old = {
                "network": {
                    "eth0": (1000, 2000),
                    "eth1": (3000, 4000),
                    "bond0": (4000, 6000),
                    "qvs0": (10000, 12000),
                    "veth123": (50000, 60000),
                },
                "namespace_source": "host_pid1",
                "primary": "qvs0",
            }
            current = {
                "network": {
                    "eth0": (1236, 42186),
                    "eth1": (7419, 4091),
                    "bond0": (8655, 46277),
                    "qvs0": (13689, 51805),
                    "veth123": (81706, 63681),
                },
                "namespace_source": "host_pid1",
                "primary": "qvs0",
            }
            lines = module.network_lines(old, current, 1.0)
            text = "\n".join(lines)

            # Alpha.5: qvs0 routes through the active Bond/Trunk, so the
            # aggregate interface becomes the primary network path.
            self.assertIn(
                'qnap_host_network_primary_receive_bytes_per_second{interface="bond0",source="proc",namespace_source="host_pid1",selection="link_aggregation"} 4655.000000',
                text,
            )
            self.assertIn(
                'qnap_host_network_primary_transmit_bytes_per_second{interface="bond0",source="proc",namespace_source="host_pid1",selection="link_aggregation"} 40277.000000',
                text,
            )
            self.assertIn(
                'qnap_host_network_route_info{route_interface="qvs0",interface_type="qnap_switch",selected_interface="bond0",selection="link_aggregation"} 1',
                text,
            )
            self.assertIn('qnap_host_network_adapter_receive_bytes_per_second{adapter="Adapter 1",interface="eth0"', text)
            self.assertIn('qnap_host_network_adapter_receive_bytes_per_second{adapter="Adapter 2",interface="eth1"', text)
            self.assertIn('qnap_host_network_aggregate_receive_bytes_per_second{interface="bond0"', text)
            self.assertNotIn('qnap_host_network_adapter_receive_bytes_per_second{adapter=', "\n".join(line for line in lines if 'interface="qvs0"' in line))
            self.assertNotIn('qnap_host_network_adapter_receive_bytes_per_second{adapter=', "\n".join(line for line in lines if 'interface="veth123"' in line))
        finally:
            module.interface_type = original_type
            module.interface_state = original_state
            module.interface_alias = original_alias
            module.interface_speed = original_speed


if __name__ == "__main__":
    unittest.main()
