from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / 'frontend/src/App.vue').read_text(encoding='utf-8')
STYLE = (ROOT / 'frontend/src/style.css').read_text(encoding='utf-8')


class Alpha10MobileUxTests(unittest.TestCase):
    def test_top_mode_switch_is_persistent_and_operable(self):
        self.assertIn('top-mode-control', APP)
        self.assertIn("@click=\"setMode('lite')\"", APP)
        self.assertIn("@click=\"setMode('full')\"", APP)
        self.assertIn('top-mode-readonly', APP)
        self.assertLess(APP.index('top-mode-control'), APP.index('core-refresh-button'))

    def test_mobile_bottom_navigation_and_safe_area_exist(self):
        self.assertIn('ALPHA10_MOBILE_UX_HARDENING', APP)
        self.assertIn('mobile-bottom-nav', APP)
        self.assertIn("page='dashboard'", APP)
        self.assertIn("page='history'", APP)
        self.assertIn("openSettings('appearance')", APP)
        self.assertIn('env(safe-area-inset-bottom', STYLE)
        self.assertIn('env(safe-area-inset-top', STYLE)

    def test_mobile_secondary_content_is_reduced(self):
        for marker in ['mobile-network-details', 'mobile-disk-card-list', 'pcie-guide-mobile', 'mobile-collector-details']:
            self.assertIn(marker, APP)
        self.assertIn('.desktop-only-detail', STYLE)
        self.assertIn('.mobile-only-detail', STYLE)
        self.assertIn('.mobile-data-card', STYLE)

    def test_mobile_settings_and_charts_are_compact(self):
        self.assertIn('scroll-snap-type: x proximity', STYLE)
        self.assertIn('height: clamp(260px, 76vw, 300px)', STYLE)
        self.assertIn('height: clamp(300px, 84vw, 340px)', STYLE)
        self.assertIn("tooltip: { trigger: 'axis', confine: mobile }", APP)
        self.assertIn('const chartFontSize = mobile ? 13 : 12', APP)


if __name__ == '__main__':
    unittest.main()
