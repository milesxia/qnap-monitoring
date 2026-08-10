from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
PCIE = (ROOT / 'exporters/qnap-pcie-exporter/qnap-pcie-collect.sh').read_text(encoding='utf-8')
APP = (ROOT / 'frontend/src/App.vue').read_text(encoding='utf-8')
DOCKERFILE = (ROOT / 'Dockerfile').read_text(encoding='utf-8')
COMPOSE = (ROOT / 'docker-compose.yml').read_text(encoding='utf-8')
WORKFLOW = (ROOT / '.github/workflows/build-and-push.yml').read_text(encoding='utf-8')
PACKAGE = (ROOT / 'frontend/package.json').read_text(encoding='utf-8')
LOCK = (ROOT / 'frontend/package-lock.json').read_text(encoding='utf-8')
TELEGRAF = (ROOT / 'exporters/qnap-pcie-exporter/telegraf.conf').read_text(encoding='utf-8')


class Alpha9PcieTelemetryTests(unittest.TestCase):
    def test_release_line_has_advanced_to_v10_alpha1(self):
        for text in (DOCKERFILE, COMPOSE, WORKFLOW, PACKAGE, LOCK):
            self.assertIn('10.0.0-alpha.1', text)
        self.assertNotIn('10.0.0-rc.', PACKAGE)

    def test_pcie_helper_is_not_recursive(self):
        self.assertIn('ALPHA9_PCIE_CHART_FIX', APP)
        self.assertIn("return styledLineOption('pcie', series, unit, { ...options, showSinglePoint: true })", APP)
        self.assertNotIn('return pcieLineOption( series', APP)
        self.assertNotIn('return pcieLineOption(series', APP)

    def test_single_point_visibility_remains(self):
        self.assertIn('showSinglePoint && item.data.length === 1', APP)
        self.assertIn('symbolSize: showSinglePoint && item.data.length === 1', APP)

    def test_nvidia_host_root_is_primary(self):
        self.assertIn('QNAP_PCIE_HOST_ROOT:-/host-proc/1/root', PCIE)
        self.assertIn('run_nvidia_host_chroot', PCIE)
        self.assertIn('chroot "$HOST_ROOT" /bin/sh', PCIE)
        self.assertIn('run_nvidia_container_direct', PCIE)
        self.assertLess(PCIE.index('run_nvidia_host_chroot'), PCIE.index('run_nvidia_container_direct'))

    def test_nvidia_binary_can_be_discovered_through_host_root(self):
        self.assertIn('[ ! -x "$HOST_ROOT$p" ] && [ ! -x "$p" ]', PCIE)

    def test_nvidia_metrics_are_optional_not_faked(self):
        for field in (
            'utilization_percent', 'memory_total_bytes', 'memory_used_bytes',
            'memory_usage_percent', 'temperature_celsius', 'fan_percent',
            'power_watts', 'encoder_percent', 'decoder_percent',
        ):
            self.assertIn(field, PCIE)
        self.assertIn('is_number "$fan_percent"', PCIE)
        self.assertIn('is_number "$npower"', PCIE)

    def test_bounded_nvidia_status_and_diagnostics(self):
        self.assertIn('qnap_pcie_nvidia_telemetry,method=%s,status=%s', PCIE)
        self.assertIn('head -c 4096', PCIE)
        for status in ('package_missing', 'binary_missing', 'execution_failed', 'empty_output', 'parse_failed', 'ok'):
            self.assertIn(status, PCIE)
        self.assertIn('function pcieNoMetricMessage(device)', APP)
        self.assertNotIn('nvidia-last-error.log`', APP)

    def test_serial_bus_expansion_class_can_be_recognized(self):
        self.assertIn('01|02|03|04|0c|0d|10|12|13', PCIE)

    def test_direct_nvme_is_auto_recognized(self):
        self.assertIn('has_nvme_controller "$bdf"', PCIE)
        self.assertIn('known_expansion_driver "$driver"', PCIE)

    def test_hba_throughput_is_not_fabricated(self):
        self.assertIn('for ctrlpath in "$SYS_ROOT"/class/nvme/nvme*', PCIE)
        self.assertIn('当前不伪造 HBA/JBOD 控制器吞吐', APP)

    def test_pcie_poll_interval_stays_30_seconds(self):
        self.assertIn('interval = "30s"', TELEGRAF)

    def test_existing_pcie_chart_metric_names_remain(self):
        for metric in (
            'qnap_pcie_gpu_utilization_percent',
            'qnap_pcie_gpu_memory_usage_percent',
            'qnap_pcie_gpu_temperature_celsius',
            'qnap_pcie_nic_receive_bits_per_second',
            'qnap_pcie_nic_transmit_bits_per_second',
            'qnap_pcie_storage_read_bytes_per_second',
            'qnap_pcie_storage_write_bytes_per_second',
        ):
            self.assertIn(metric, APP)

    def test_multiarch_frontend_build_fix_remains(self):
        self.assertIn('FROM --platform=$BUILDPLATFORM node:${NODE_VERSION} AS frontend-build', DOCKERFILE)


if __name__ == '__main__':
    unittest.main()
