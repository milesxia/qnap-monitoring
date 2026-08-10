from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / 'frontend/src/App.vue').read_text(encoding='utf-8')
STYLE = (ROOT / 'frontend/src/mobile.css').read_text(encoding='utf-8')
MOBILE = (ROOT / 'frontend/src/components/MobilePerformanceVisual.vue').read_text(encoding='utf-8')


class Alpha10MobileUxV3Tests(unittest.TestCase):
    def test_mode_switch_is_always_visible_but_rbac_remains(self):
        self.assertIn('class="mode-switch top-mode-switch"', APP)
        self.assertNotIn('v-if="canOperate" class="mode-switch top-mode-switch"', APP)
        self.assertGreaterEqual(APP.count(':disabled="!canOperate"'), 2)

    def test_phone_typography_and_touch_targets_remain_product_scale(self):
        self.assertIn('body { font-size: 16px; line-height: 1.55; }', STYLE)
        self.assertIn('.panel-title h2 { font-size: 18px;', STYLE)
        self.assertIn('min-height: 52px;', STYLE)
        self.assertIn('min-height: 58px;', STYLE)
        self.assertIn('font-size: clamp(26px, 7.6vw, 34px);', MOBILE)
        self.assertIn('min-height: 132px;', MOBILE)

    def test_mobile_information_hierarchy_remains_prioritized(self):
        for marker in ['dashboard-section-group--thermal','dashboard-section-label--storage','history-content','history-section--network','mobile-share-details','mobile-process-details']:
            self.assertIn(marker, APP)
        self.assertIn('.dashboard-content > .dashboard-section--network { order: 3; }', STYLE)
        self.assertIn('.dashboard-content > .dashboard-section--pcie { order: 7; }', STYLE)
        self.assertIn('.history-content > .history-section--network { order: 2; }', STYLE)

    def test_mobile_breakpoint_and_charts_are_readable(self):
        self.assertIn('@media (max-width: 768px)', STYLE)
        self.assertIn('height: clamp(300px, 82vw', STYLE)
        self.assertIn('height: clamp(330px, 90vw', STYLE)
        self.assertIn('const chartFontSize = mobile ? 13 : 12', APP)
        self.assertIn("tooltip: { trigger: 'axis', confine: mobile }", APP)
        self.assertIn('left: mobile ? 60 : 58', APP)

    def test_secondary_tables_remain_mobile_cards(self):
        self.assertIn('mobile-share-details', APP)
        self.assertIn('mobile-process-card', APP)
        self.assertIn('desktop-only-detail', APP)
        self.assertIn('.mobile-data-card dd {', STYLE)


if __name__ == '__main__':
    unittest.main()
