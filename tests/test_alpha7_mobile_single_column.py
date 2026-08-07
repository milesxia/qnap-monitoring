from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
STYLE = ROOT / "frontend/src/style.css"
APP = ROOT / "frontend/src/App.vue"


class Alpha7MobileSingleColumnTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.style = STYLE.read_text(encoding="utf-8")
        cls.app = APP.read_text(encoding="utf-8")

    def test_mobile_marker_and_breakpoint_exist(self):
        self.assertIn("V9 alpha.7 mobile single-column optimization", self.style)
        self.assertIn("@media (max-width: 640px)", self.style)

    def test_mobile_primary_layouts_are_single_column(self):
        block = self.style.split("/* V9 alpha.7 mobile single-column optimization */", 1)[1]
        for selector in [".overview-grid", ".grid-2", ".cards.four", ".cards.three", ".collector-grid", ".hardware-grid", ".pcie-chart-grid"]:
            self.assertIn(selector, block)
        self.assertIn("grid-template-columns: minmax(0, 1fr) !important", block)

    def test_mobile_typography_and_touch_targets_are_enlarged(self):
        block = self.style.split("/* V9 alpha.7 mobile single-column optimization */", 1)[1]
        self.assertIn("font-size: 29px", block)
        self.assertIn("min-height: 44px", block)
        self.assertIn("font-size: 16px", block)

    def test_mobile_charts_are_not_shrunk_to_desktop_density(self):
        block = self.style.split("/* V9 alpha.7 mobile single-column optimization */", 1)[1]
        self.assertIn("--alpha7-chart-min: 320px", block)
        self.assertIn("--alpha7-history-min: 350px", block)
        self.assertIn("height: clamp(320px, 92vw, 390px)", block)

    def test_echarts_uses_mobile_font_size(self):
        self.assertIn("function isMobileChartViewport()", self.app)
        self.assertIn("const chartFontSize = mobile ? 13 : 12", self.app)
        self.assertIn("fontSize: chartFontSize", self.app)

    def test_mobile_tables_scroll_instead_of_squeezing(self):
        block = self.style.split("/* V9 alpha.7 mobile single-column optimization */", 1)[1]
        self.assertIn("-webkit-overflow-scrolling: touch", block)
        self.assertIn("table { min-width: 680px; }", block)


if __name__ == "__main__":
    unittest.main()
