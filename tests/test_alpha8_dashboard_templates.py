from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / 'frontend/src/App.vue').read_text(encoding='utf-8')
TEMPLATES = (ROOT / 'frontend/src/dashboardTemplates.js').read_text(encoding='utf-8')
CSS = (ROOT / 'frontend/src/dashboardTemplates.css').read_text(encoding='utf-8')
METRIC = (ROOT / 'frontend/src/components/MetricVisual.vue').read_text(encoding='utf-8')
STYLE = (ROOT / 'frontend/src/style.css').read_text(encoding='utf-8')


class Alpha8DashboardTemplateTests(unittest.TestCase):
    def test_exact_twelve_builtin_templates_exist(self):
        ids = [
            'p01-light-monitor', 'p02-system-detail', 'p03-classic-panel', 'p04-gauge-center',
            'p05-ops-wallboard', 'p07-realtime-pulse', 'p09-hardware-monitor', 'p10-server-console',
            'p12-network-center', 'p15-homelab-cards', 'p17-nas-hardware', 'p20-minimal-metrics',
        ]
        for template_id in ids:
            self.assertIn(f"id: '{template_id}'", TEMPLATES)
        self.assertEqual(TEMPLATES.count("id: 'p"), 12)
        self.assertIn("DEFAULT_TEMPLATE_ID = 'p03-classic-panel'", TEMPLATES)

    def test_one_click_preview_apply_and_cancel_are_available(self):
        for marker in [
            'previewDashboardTemplate', 'applyDashboardTemplate', 'cancelDashboardTemplatePreview',
            'dashboard-template-grid', 'templatePreview',
        ]:
            self.assertIn(marker, APP)

    def test_advanced_overview_visuals_exist(self):
        for mode in ['number', 'ring', 'gauge', 'bar', 'led', 'lcd']:
            self.assertIn(f"id: '{mode}'", TEMPLATES)
            self.assertIn(f"mode === '{mode}'" if mode != 'number' else 'metric-number', METRIC)
        self.assertIn('effectiveOverviewMode', APP)
        self.assertIn('setWidgetOverride', APP)

    def test_advanced_chart_visuals_exist(self):
        for mode in ['line', 'area', 'smooth', 'bar', 'step']:
            self.assertIn(f"id: '{mode}'", TEMPLATES)
        self.assertIn('styledLineOption', APP)
        self.assertIn('effectiveChartMode', APP)
        self.assertIn("chartMode === 'bar'", APP)
        self.assertIn("chartMode === 'smooth'", APP)
        self.assertIn("chartMode === 'step'", APP)

    def test_custom_template_persistence_exists(self):
        self.assertIn('customTemplates', APP)
        self.assertIn('saveCurrentAsCustomTemplate', APP)
        self.assertIn('deleteCustomTemplate', APP)
        self.assertIn('widgetOverrides', APP)
        self.assertIn('chartOverrides', APP)

    def test_template_engine_does_not_replace_mobile_single_column_rule(self):
        self.assertIn('V9 alpha.7 mobile single-column optimization', STYLE)
        self.assertIn('@media (max-width: 640px)', CSS)
        self.assertIn('grid-template-columns: minmax(0, 1fr) !important', CSS)
        self.assertIn('p12-network-center', CSS)

    def test_version_and_multiarch_frontend_build_are_correct(self):
        for relative in ['frontend/package.json', 'Dockerfile', 'docker-compose.yml', '.github/workflows/build-and-push.yml']:
            text = (ROOT / relative).read_text(encoding='utf-8')
            self.assertIn('10.0.0-alpha.1', text)
        dockerfile = (ROOT / 'Dockerfile').read_text(encoding='utf-8')
        self.assertIn('FROM --platform=$BUILDPLATFORM node:${NODE_VERSION} AS frontend-build', dockerfile)

    def test_template_css_and_metric_renderer_are_imported(self):
        self.assertIn("import MetricVisual from './components/MetricVisual.vue'", APP)
        self.assertIn("import './dashboardTemplates.css'", APP)
        self.assertIn('V9 alpha.8 - dashboard template engine and metric renderers', CSS)
        self.assertIn('<MetricVisual', APP)

    def test_theme_switch_rebinds_echarts_without_waiting_for_next_poll(self):
        for marker in [
            'refreshMountedChartsForAppearance', 'disposeDetachedCharts', 'echarts.getInstanceByDom(el)',
            'current.getDom?.() !== el', "if (value === 'dashboard' || value === 'history')",
            'await nextChartFrame()',
        ]:
            self.assertIn(marker, APP)

    def test_pcie_accessory_visualization_uses_real_detected_metrics(self):
        for marker in [
            'PCIE_ACCESSORY_GUIDE', 'pcieChartCapabilities', 'pcieDeviceStats', 'pcieMetricsForDevice',
            'qnap_pcie_gpu_utilization_percent', 'qnap_pcie_nic_receive_bits_per_second',
            'qnap_pcie_storage_read_bytes_per_second', 'pcie-device-card-grid',
            '不生成虚假曲线',
        ]:
            self.assertIn(marker, APP)
        self.assertIn('V9 alpha.8 - PCIe accessory visualization', CSS)



if __name__ == '__main__':
    unittest.main()
