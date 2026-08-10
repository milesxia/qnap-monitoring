from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / 'frontend/src/App.vue').read_text(encoding='utf-8')
STYLE = (ROOT / 'frontend/src/style.css').read_text(encoding='utf-8') + "\n" + (ROOT / 'frontend/src/mobile.css').read_text(encoding='utf-8')


class Alpha10MobileUxTests(unittest.TestCase):
    def test_top_mode_switch_remains_persistent_and_operable(self):
        self.assertIn('top-mode-control', APP)
        self.assertIn("@click=\"setMode('lite')\"", APP)
        self.assertIn("@click=\"setMode('full')\"", APP)
        self.assertGreaterEqual(APP.count(':disabled="!canOperate"'), 2)
        self.assertLess(APP.index('top-mode-control'), APP.index('core-refresh-button'))

    def test_mobile_bottom_navigation_and_safe_area_remain(self):
        self.assertIn('mobile-bottom-nav', APP)
        self.assertIn('mobile-nav-icon', APP)
        self.assertIn('env(safe-area-inset-bottom', STYLE)
        self.assertIn('env(safe-area-inset-top', STYLE)

    def test_mobile_secondary_content_is_reduced(self):
        for marker in ['mobile-network-details', 'mobile-disk-card-list', 'pcie-guide-mobile', 'mobile-collector-details']:
            self.assertIn(marker, APP)
        self.assertIn('.desktop-only-detail', STYLE)
        self.assertIn('.mobile-only-detail', STYLE)
        self.assertIn('.mobile-data-card', STYLE)

    def test_mobile_charts_keep_readable_axes(self):
        self.assertIn('height: clamp(300px, 82vw', STYLE)
        self.assertIn('height: clamp(330px, 90vw', STYLE)
        self.assertIn("tooltip: { trigger: 'axis', confine: mobile }", APP)
        self.assertIn('const chartFontSize = mobile ? 13 : 12', APP)


if __name__ == '__main__':
    unittest.main()
