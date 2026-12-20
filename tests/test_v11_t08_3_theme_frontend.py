"""The theme runtime and editor are wired into the dashboard and the admin."""
from __future__ import annotations

import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "frontend" / "src"


def read(rel: str) -> str:
    return (SRC / rel).read_text(encoding="utf-8")


class ThemeFrontendTests(unittest.TestCase):
    def test_runtime_starts_with_the_app_and_follows_sign_in(self):
        self.assertIn("initTheme(router)", read("main.js"))
        app = read("App.vue")
        self.assertEqual(app.count("reloadTheme()"), 3, "after restoring a session, after signing in, after applying imported wallpapers")
        self.assertIn("resetTheme()", app)
        self.assertIn("resetTheme()", read("admin/AdminShell.vue"))

    def test_scopes_follow_the_route(self):
        runtime = read("theme/runtime.js")
        self.assertIn("to.path.startsWith('/admin') ? 'admin' : 'dashboard'", runtime)
        self.assertIn("attributeFilter: ['data-skin']", runtime)

    def test_motion_respects_visibility_reduced_motion_and_phones(self):
        runtime = read("theme/runtime.js")
        self.assertIn("(prefers-reduced-motion: reduce)", runtime)
        self.assertIn("state.effect?.stop()", runtime)
        self.assertIn("state.video?.pause()", runtime)
        self.assertIn("mobile: mobileQuery?.matches", runtime)
        self.assertIn("FRAME_MS = 1000 / 30", read("theme/effects.js"))

    def test_editor_is_available_in_both_places(self):
        self.assertIn('<ThemeEditor :can-admin="canOperate" />', read("App.vue"))
        self.assertIn('<ThemeEditor initial-scope="admin" :can-admin="true"', read("admin/AdminShell.vue"))
        editor = read("theme/ThemeEditor.vue")
        self.assertIn("onBeforeUnmount(clearPreview)", editor)
        self.assertIn("'/api/auth/appearance/theme'", editor)
        self.assertIn("request.upload.onprogress", editor)

    def test_startup_code_avoids_apis_missing_on_older_tablets(self):
        for rel in ("theme/theme.js", "theme/runtime.js", "theme/effects.js"):
            self.assertNotIn("Object.hasOwn(", read(rel), rel)
            self.assertNotIn("structuredClone(", read(rel), rel)


if __name__ == "__main__":
    unittest.main()
