import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PCIE = (ROOT / "exporters/qnap-pcie-exporter/qnap-pcie-collect.sh").read_text(encoding="utf-8")
APP = (ROOT / "frontend/src/App.vue").read_text(encoding="utf-8")
DOCKERFILE = (ROOT / "Dockerfile").read_text(encoding="utf-8")
TELEGRAF = (ROOT / "exporters/qnap-pcie-exporter/telegraf.conf").read_text(encoding="utf-8")


class Alpha8NvidiaTelemetryTests(unittest.TestCase):
    def test_host_root_path_is_configured(self):
        self.assertIn('QNAP_PCIE_HOST_ROOT:-/host-proc/1/root', PCIE)
        self.assertIn('QNAP_PCIE_HOST_ROOT=/host-proc/1/root', DOCKERFILE)

    def test_qnap_nvidia_package_discovery_remains(self):
        self.assertIn('get_qpkg_path NVIDIA_GPU_DRV', PCIE)
        self.assertIn('usr/lib/bin/nvidia-smi', PCIE)

    def test_host_chroot_is_primary_and_container_direct_is_fallback(self):
        host_pos = PCIE.index('run_nvidia_host_chroot')
        direct_pos = PCIE.index('run_nvidia_container_direct')
        self.assertLess(host_pos, direct_pos)
        self.assertIn('chroot "$HOST_ROOT" /bin/sh', PCIE)
        self.assertIn('NVIDIA_METHOD="container_direct"', PCIE)

    def test_no_eval_is_used(self):
        self.assertNotIn('eval ', PCIE)
        self.assertNotIn('eval\t', PCIE)

    def test_bounded_diagnostic_file(self):
        self.assertIn('nvidia-last-error.log', PCIE)
        self.assertIn('head -c 4096', PCIE)

    def test_bounded_status_metric(self):
        self.assertIn('qnap_pcie_nvidia_telemetry,method=%s,status=%s', PCIE)
        for status in ('package_missing', 'binary_missing', 'execution_failed', 'empty_output', 'parse_failed', 'ok'):
            self.assertIn(status, PCIE)

    def test_bus_id_normalization_remains(self):
        self.assertIn('sub(/^00000000:/, "0000:", bus)', PCIE)

    def test_nvidia_metrics_remain_real_and_optional(self):
        for field in (
            'utilization_percent', 'memory_total_bytes', 'memory_used_bytes',
            'memory_usage_percent', 'temperature_celsius', 'fan_percent',
            'power_watts', 'encoder_percent', 'decoder_percent',
        ):
            self.assertIn(field, PCIE)
        self.assertIn('is_number "$npower"', PCIE)
        self.assertIn('is_number "$fan_percent"', PCIE)

    def test_pcie_interval_stays_30_seconds(self):
        self.assertIn('interval = "30s"', TELEGRAF)

    def test_single_pcie_point_is_visible(self):
        self.assertIn('ALPHA8_PCIE_SINGLE_POINT_FIX', APP)
        self.assertIn('showSinglePoint && item.data.length === 1', APP)
        self.assertIn('function pcieLineOption(', APP)
        self.assertIn('showSinglePoint: true', APP)

    def test_cpu_network_charts_do_not_enable_single_point_mode(self):
        self.assertIn("styledLineOption('cpuMemory'", APP)
        self.assertIn("styledLineOption('network'", APP)

    def test_version_is_not_promoted_to_rc(self):
        package_json = (ROOT / "frontend/package.json").read_text(encoding="utf-8")
        self.assertIn('10.0.0-alpha.2', package_json)
        self.assertNotIn('10.0.0-rc.', package_json)


if __name__ == "__main__":
    unittest.main()
