from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "frontend/src/App.vue").read_text(encoding="utf-8")
CSS = (ROOT / "frontend/src/apple-ui.css").read_text(encoding="utf-8")


class V10Alpha2AppleUITests(unittest.TestCase):
    def test_version_is_alpha2(self):
        for rel in ["Dockerfile", "docker-compose.yml", ".github/workflows/build-and-push.yml", "frontend/package.json", "frontend/package-lock.json", "app/config.py"]:
            self.assertIn("10.0.0-alpha.2", (ROOT / rel).read_text(encoding="utf-8"))
        self.assertIn("milesxia/qnap-monitoring:10.0.0-alpha.2", (ROOT / "README.md").read_text(encoding="utf-8"))

    def test_apple_layer_is_loaded_after_mobile_layer(self):
        self.assertIn("import './mobile.css'", APP)
        self.assertIn("import './apple-ui.css'", APP)
        self.assertLess(APP.index("import './mobile.css'"), APP.index("import './apple-ui.css'"))

    def test_glass_is_limited_to_navigation_and_controls(self):
        self.assertIn(".topbar", CSS)
        self.assertIn(".mobile-bottom-nav", CSS)
        self.assertIn("backdrop-filter", CSS)
        self.assertIn(".overview-card", CSS)
        self.assertIn("background-image", CSS)

    def test_motion_respects_accessibility_preferences(self):
        self.assertIn("prefers-reduced-motion: reduce", CSS)
        self.assertIn("prefers-reduced-transparency: reduce", CSS)
        self.assertIn("prefers-contrast: more", CSS)

    def test_echarts_animation_is_bounded_and_respects_reduced_motion(self):
        start = APP.index("function lineOption(")
        end = APP.find("\nfunction ", start + 1)
        block = APP[start:end if end != -1 else len(APP)]
        self.assertIn("matchMedia?.('(prefers-reduced-motion: reduce)')", block)
        self.assertIn("animationDurationUpdate", block)
        self.assertIn("animationEasingUpdate", block)

    def test_theme_tokens_are_reused(self):
        for token in ["--skin-accent", "--skin-border", "--skin-surface-strong", "--skin-shadow", "--skin-text"]:
            self.assertIn(token, CSS)


if __name__ == "__main__":
    unittest.main()
