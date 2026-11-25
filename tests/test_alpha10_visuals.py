from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
METRIC = (ROOT / 'frontend/src/components/MetricVisual.vue').read_text(encoding='utf-8')
MOBILE = (ROOT / 'frontend/src/components/MobilePerformanceVisual.vue').read_text(encoding='utf-8')
APP = (ROOT / 'frontend/src/App.vue').read_text(encoding='utf-8')
CSS = (ROOT / 'frontend/src/dashboardTemplates.css').read_text(encoding='utf-8')
DOCKERFILE = (ROOT / 'Dockerfile').read_text(encoding='utf-8')
COMPOSE = (ROOT / 'docker-compose.yml').read_text(encoding='utf-8')
WORKFLOW = (ROOT / '.github/workflows/build-and-push.yml').read_text(encoding='utf-8')
PACKAGE = (ROOT / 'frontend/package.json').read_text(encoding='utf-8')
LOCK = (ROOT / 'frontend/package-lock.json').read_text(encoding='utf-8')
CONFIG = (ROOT / 'app/config.py').read_text(encoding='utf-8')


class Alpha10VisualTests(unittest.TestCase):
    def test_version_consistency(self):
        for text in (DOCKERFILE, COMPOSE, WORKFLOW, PACKAGE, LOCK, CONFIG):
            self.assertIn('10.0.0-alpha.2', text)

    def test_gauge_maps_left_top_right(self):
        self.assertIn('ALPHA10_GAUGE_ALIGNMENT', METRIC)
        self.assertIn('180 + percentage.value * 1.8', METRIC)
        self.assertNotIn('-90 + percentage.value * 1.8', METRIC)
        self.assertRegex(CSS, r'\.metric-gauge__needle\s*\{[^}]*top:\s*63px;')
        self.assertRegex(CSS, r'\.metric-gauge__needle\s*\{[^}]*left:\s*63px;')
        self.assertIn('transform-origin: 1px 1px;', CSS)

    def test_mobile_visual_is_independent_component(self):
        self.assertIn("import MobilePerformanceVisual from './components/MobilePerformanceVisual.vue'", APP)
        self.assertGreaterEqual(APP.count('<MobilePerformanceVisual'), 7)
        self.assertIn(":mode=\"effectiveOverviewMode('temperature')\"", APP)
        self.assertIn('kind="fan"', APP)
        self.assertIn('kind="network"', APP)
        self.assertIn('desktop-performance-visuals', APP)
        self.assertIn('mobile-performance-grid', APP)
        self.assertIn('@media (prefers-reduced-motion: reduce)', MOBILE)
        self.assertIn('mobile-network-flow', MOBILE)
        self.assertIn('mobile-fan-spin', MOBILE)
        self.assertIn('conic-gradient', MOBILE)

    def test_mobile_and_desktop_visibility_are_separate(self):
        self.assertIn('.mobile-performance-grid { display: none; }', CSS)
        self.assertIn('.desktop-performance-visuals { display: none !important; }', CSS)
        self.assertIn('.mobile-performance-grid {', CSS)


if __name__ == '__main__':
    unittest.main()
