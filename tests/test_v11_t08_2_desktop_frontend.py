"""The service desktop is wired into the dashboard and keeps its safety rules."""
from __future__ import annotations

import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "frontend" / "src"


class ServiceDesktopFrontendTests(unittest.TestCase):
    def setUp(self):
        self.app = (SRC / "App.vue").read_text(encoding="utf-8")
        self.desktop = (SRC / "desktop" / "ServiceDesktop.vue").read_text(encoding="utf-8")
        self.css = (SRC / "desktop" / "desktop.css").read_text(encoding="utf-8")

    def test_home_page_shows_monitoring_and_the_lazy_loaded_desktop_side_by_side(self):
        self.assertIn("defineAsyncComponent(() => import('./desktop/ServiceDesktop.vue'))", self.app)
        self.assertIn("const MAIN_PAGES = ['home', 'history']", self.app)
        self.assertIn('<div v-if="page===\'home\'" class="home-split" :data-split="homeSplit" :data-direction="homeDirection"', self.app)
        monitor = self.app.index('class="home-pane home-pane--monitor"')
        desktop = self.app.index('class="home-pane home-pane--desktop"')
        self.assertLess(monitor, self.app.index('class="content dashboard-content"'))
        self.assertLess(self.app.index('class="content dashboard-content"'), desktop)
        self.assertLess(desktop, self.app.index('<ServiceDesktop :user="user"'))
        self.assertEqual(self.app.count("page='home'"), 2, "top bar and phone navigation both link the home page")
        self.assertNotIn("page='desktop'", self.app)
        self.assertNotIn("page='dashboard'", self.app)
        self.assertIn("if (data.user?.display) page.value = 'home'", self.app)

    def test_old_page_names_and_shortcuts_open_the_home_page(self):
        self.assertIn("const OLD_PAGES = { dashboard: 'home', desktop: 'home' }", self.app)

    def test_layout_is_saved_per_device_with_conflict_detection(self):
        self.assertIn("/api/layouts/desktop?device=${device.value}", self.desktop)
        self.assertIn("expected_updated_at: savedAt.value", self.desktop)
        self.assertIn("layout_conflict", self.desktop)
        self.assertIn("matchMedia('(max-width: 760px)')", self.desktop)

    def test_display_sessions_never_write(self):
        self.assertIn("const readOnly = computed(() => Boolean(props.user.display))", self.desktop)
        self.assertIn("if (readOnly.value) return true", self.desktop)
        self.assertIn('v-if="!readOnly && cards.length"', self.desktop)

    def test_links_open_safely_in_a_new_tab(self):
        self.assertIn('target="_blank" rel="noopener noreferrer"', self.desktop)

    def test_display_mode_hides_dashboard_chrome_and_keeps_screen_on(self):
        self.assertIn("navigator.wakeLock.request('screen')", self.desktop)
        self.assertIn("requestFullscreen", self.desktop)
        self.assertIn("body.qm-display-mode .topbar", self.css)
        self.assertIn("body.qm-display-mode .mobile-bottom-nav", self.css)

    def test_dragging_uses_pointer_events_from_a_grip(self):
        self.assertIn('@pointerdown.stop.prevent="startDrag($event, item)"', self.desktop)
        self.assertIn("touch-action: none", self.css)


if __name__ == "__main__":
    unittest.main()


class LayoutTemplateWiringTests(unittest.TestCase):
    def test_layout_only_templates_keep_the_skin(self):
        app = (SRC / "App.vue").read_text(encoding="utf-8")
        self.assertEqual(app.count("if (template.skin) skin.value = template.skin"), 2, "apply and preview")
        self.assertIn("(Boolean(base.skin) && skin.value !== base.skin)", app)
        self.assertIn("import './dashboardLayouts.css'", app)
        self.assertIn(':style="thumbStyle(item.thumb?.[n - 1])"', app)

    def test_desktop_template_is_part_of_the_saved_layout(self):
        desktop = (SRC / "desktop" / "ServiceDesktop.vue").read_text(encoding="utf-8")
        self.assertIn(':data-template="template.id"', desktop)
        self.assertIn("layout.value = { ...layout.value, template: id }", desktop)
        self.assertIn("effectiveSize(layout.value, item)", desktop)
