from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / 'frontend/src/App.vue').read_text(encoding='utf-8')
STYLE = (ROOT / 'frontend/src/style.css').read_text(encoding='utf-8')
MOBILE = (ROOT / 'frontend/src/components/MobilePerformanceVisual.vue').read_text(encoding='utf-8')


class Alpha10MobileUxV3Tests(unittest.TestCase):
    def test_mode_switch_is_always_visible_but_rbac_remains(self):
        self.assertIn('ALPHA10_MOBILE_UX_V3', APP)
        self.assertIn('class="mode-switch top-mode-switch"', APP)
        self.assertNotIn('v-if="canOperate" class="mode-switch top-mode-switch"', APP)
        self.assertGreaterEqual(APP.count(':disabled="!canOperate"'), 2)
        self.assertIn("@click=\"setMode('lite')\"", APP)
        self.assertIn("@click=\"setMode('full')\"", APP)
        self.assertIn("full: mode==='full'", APP)

    def test_phone_typography_and_touch_targets_are_product_scale(self):
        self.assertIn('body { font-size: 16px; line-height: 1.55; }', STYLE)
        self.assertIn('.panel-title h2 { font-size: 18px;', STYLE)
        self.assertIn('min-height: 52px;', STYLE)
        self.assertIn('min-height: 58px;', STYLE)
        self.assertIn('.mobile-performance-visual__head span { font-size: 13px;', MOBILE)
        self.assertIn('font-size: clamp(26px, 7.6vw, 34px);', MOBILE)
        self.assertIn('min-height: 132px;', MOBILE)

    def test_mobile_information_hierarchy_is_reordered(self):
        for marker in ['dashboard-section-group--thermal','dashboard-section-label--storage','history-content','history-section--network','mobile-share-details','mobile-process-details']:
            self.assertIn(marker, APP)
        self.assertIn('.dashboard-content > .dashboard-section--network { order: 3; }', STYLE)
        self.assertIn('.dashboard-content > .dashboard-section--pcie { order: 7; }', STYLE)
        self.assertIn('.history-content > .history-section--network { order: 2; }', STYLE)

    def test_mobile_breakpoint_and_charts_are_readable(self):
        self.assertIn('@media (max-width: 768px)', STYLE)
        self.assertIn('height: clamp(300px, 82vw, 340px);', STYLE)
        self.assertIn('height: clamp(330px, 90vw, 380px);', STYLE)
        self.assertIn('const chartFontSize = mobile ? 13 : 12', APP)
        self.assertIn("tooltip: { trigger: 'axis', confine: mobile }", APP)
        self.assertIn('left: mobile ? 60 : 58', APP)

    def test_secondary_tables_become_mobile_cards(self):
        self.assertIn('mobile-share-details', APP)
        self.assertIn('mobile-process-card', APP)
        self.assertIn('desktop-only-detail', APP)
        self.assertIn('.mobile-data-card dd { font-size: 15px;', STYLE)


if __name__ == '__main__':
    unittest.main()
