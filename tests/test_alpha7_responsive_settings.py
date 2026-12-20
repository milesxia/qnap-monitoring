from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "frontend/src/App.vue").read_text(encoding="utf-8")
CSS = (ROOT / "frontend/src/style.css").read_text(encoding="utf-8")


class Alpha7ResponsiveSettingsTests(unittest.TestCase):
    def test_global_sidebar_removed(self):
        self.assertNotIn('<aside class="sidebar">', APP)
        self.assertIn('class="top-actions"', APP)
        self.assertIn("openSettings('appearance')", APP)

    def test_settings_center(self):
        self.assertIn("const settingsSection = ref('appearance')", APP)
        self.assertIn("settingsSection==='system' && canOperate", APP)
        # Accounts and roles are managed in the admin area (用户与权限) since 11.0.0-alpha.6.
        self.assertNotIn("settingsSection==='users'", APP)
        self.assertIn("settingsSection==='dashboard'", APP)
        self.assertIn("settingsSection==='navigation' && canOperate", APP)
        self.assertIn("settingsSection==='account'", APP)
        self.assertIn("settingsSection==='info'", APP)

    def test_per_browser_layout_preference(self):
        self.assertIn("const LAYOUTS = [", APP)
        self.assertIn("root.dataset.layout = layout.value", APP)
        self.assertIn("layout: layout.value", APP)
        self.assertIn("async function setLayout(nextLayout)", APP)

    def test_fluid_layout(self):
        self.assertIn("repeat(auto-fit", CSS)
        self.assertIn("var(--alpha7-overview-min)", CSS)
        self.assertIn("height: clamp(var(--alpha7-chart-min)", CSS)
        self.assertIn("height: clamp(var(--alpha7-history-min)", CSS)
        self.assertIn(".sidebar { display: none !important; }", CSS)

    def test_resize_observer(self):
        self.assertIn("new ResizeObserver", APP)
        self.assertIn("observeChartElements()", APP)
        self.assertIn("chartResizeObserver?.disconnect()", APP)


if __name__ == "__main__":
    unittest.main()
