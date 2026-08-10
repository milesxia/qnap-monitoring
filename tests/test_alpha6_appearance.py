from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "frontend/src/App.vue"
STYLE = ROOT / "frontend/src/style.css"


class Alpha6AppearanceTests(unittest.TestCase):
    def test_dashboard_skins_and_density_are_present(self):
        app = APP.read_text(encoding="utf-8")
        style = STYLE.read_text(encoding="utf-8")
        for skin in ("classic", "tech", "light", "glass", "wallboard"):
            self.assertIn("id: '%s'" % skin, app)
            self.assertIn('[data-skin="%s"]' % skin, style)
        for density in ("compact", "standard", "spacious"):
            self.assertIn("id: '%s'" % density, app)
        self.assertIn('[data-density="compact"]', style)
        self.assertIn('[data-density="spacious"]', style)

    def test_appearance_is_account_synced_with_browser_cache_and_chart_colors_follow_skin(self):
        app = APP.read_text(encoding="utf-8")
        self.assertIn("localStorage.setItem(appearanceStorageKey()", app)
        self.assertIn("api('/api/auth/appearance'", app)
        self.assertIn("refreshAppearanceFromServer", app)
        self.assertIn("document.documentElement", app)
        self.assertIn("chartCssVar('--chart-text'", app)
        self.assertIn("chartCssVar('--chart-grid'", app)


if __name__ == "__main__":
    unittest.main()
