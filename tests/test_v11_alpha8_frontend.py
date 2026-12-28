"""The interface of 11.0.0-alpha.8: one shell, one place for each setting, six
design languages. Layout, charts, colours and addresses are tested in
frontend/tests; these checks keep the frontend and the backend in step."""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

from fastapi.routing import APIRoute

from app.api.auth import normalize_appearance_preferences
from app.main import app
from app.services import theme

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "frontend" / "src"


def read(rel: str) -> str:
    return (SRC / rel).read_text(encoding="utf-8")


def sources() -> list[Path]:
    return [path for path in SRC.rglob("*") if path.suffix in (".vue", ".js") and "i18n" not in path.parts]


class ApiContractTests(unittest.TestCase):
    def test_every_api_call_maps_to_a_backend_route(self):
        calls = set()
        for file in sources():
            text = re.sub(r"\$\{[^{}]*\}", "${x}", re.sub(r"\$\{refresh[^}]*\}", "", file.read_text(encoding="utf-8")))
            calls.update(re.findall(r"[`'\"(](/api/[^`'\"\s)]*)", text))
        self.assertGreater(len(calls), 60)
        paths = [route.path for route in app.router.routes if getattr(route, "path", "").startswith("/api/")]
        patterns = [re.compile("^" + re.sub(r"\\\{[^}]+\\\}", "[^/]+", re.escape(path)) + "$") for path in paths]
        samples = [re.sub(r"\{[^}]+\}", "PARAM", path) for path in paths]

        def known(raw: str) -> bool:
            raw = raw.split("?")[0]
            parts = re.split(r"(\$\{[^}]*\}?)", raw)
            client = re.compile("^" + "".join("[^/]+" if part.startswith("${") else re.escape(part) for part in parts) + "$")
            filled = re.sub(r"\$\{[^}]*\}?", "x", raw)
            return any(client.match(sample) for sample in samples) or any(pattern.match(filled) for pattern in patterns)

        self.assertEqual(sorted(raw for raw in calls if not known(raw)), [])

    def test_the_status_page_reads_only_existing_get_routes(self):
        paths = sorted(set(re.findall(r"'(/api/[^']+)'", read("admin/AdminOverview.vue"))))
        self.assertGreaterEqual(len(paths), 10)
        gets = [re.compile("^" + re.sub(r"\{[^}]+\}", "[^/]+", route.path) + "$") for route in app.router.routes if isinstance(route, APIRoute) and "GET" in route.methods]
        self.assertEqual([path for path in paths if not any(pattern.match(path.split("?")[0]) for pattern in gets)], [])

    def test_appearance_choices_are_the_same_on_both_sides(self):
        designs = re.findall(r"\{ id: '([a-z]+)', name:", read("design/designs.js"))
        self.assertEqual(len(designs), 6)
        for design in designs:
            self.assertEqual(normalize_appearance_preferences({"design": design})["design"], design)
        self.assertEqual(normalize_appearance_preferences({"design": "p01"})["design"], designs[0])
        model = read("lib/wallpaperModel.js")
        for scene in theme.SCENES:
            self.assertRegex(model, rf"SCENES = {{[^}}]*\b{scene}:")
            self.assertRegex(read("design/scenes.js"), rf"\b{scene}:")


class ShellTests(unittest.TestCase):
    def test_vue_router_is_a_locked_dependency(self):
        package = json.loads((ROOT / "frontend" / "package.json").read_text(encoding="utf-8"))
        lock = json.loads((ROOT / "frontend" / "package-lock.json").read_text(encoding="utf-8"))
        self.assertIn("vue-router", package["dependencies"])
        self.assertIn("node_modules/vue-router", lock["packages"])

    def test_pages_load_when_opened(self):
        router = read("router.js")
        self.assertIn("import HomePage from './home/HomePage.vue'", router)
        self.assertEqual(re.findall(r"^import \w+ from '\./(?:admin|settings|monitor)/", router, re.M), [])
        self.assertIn("import('../lib/echarts.js')", read("components/LineChart.vue"))

    def test_the_old_page_is_gone(self):
        for rel in ("App.vue", "Root.vue", "style.css", "admin/AdminShell.vue", "dashboardTemplates.js", "desktop", "theme"):
            self.assertFalse((SRC / rel).exists(), rel)
        text = "\n".join(path.read_text(encoding="utf-8") for path in sources())
        for gone in ("Lite 模式", "Full 模式", "/api/system/mode", "dashboardTemplates", "to=\"/admin", "path: '/admin/"):
            self.assertNotIn(gone, text, gone)

    def test_a_new_password_is_required_before_anything_else(self):
        shell = read("shell/AppShell.vue")
        self.assertLess(shell.index('v-else-if="user.must_change_password"'), shell.index('class="topnav"'))
        self.assertIn("if (!current.must_change_password)", shell)

    def test_pages_ask_for_the_role_the_api_needs(self):
        shell = read("shell/AppShell.vue")
        self.assertIn("record.meta.role", shell)
        self.assertIn('v-if="!allowed"', shell)
        nav = read("shell/nav.js")
        for page in ("navigation", "integrations", "notifications", "users", "security", "mounts", "logs"):
            self.assertRegex(nav, rf"page: '{page}'[^}}]*role: '(operator|admin)'", page)

    def test_only_a_lost_session_signs_the_user_out(self):
        self.assertIn("authentication_required", read("lib/api.js"))

    def test_wall_screens_only_show_the_home_page(self):
        self.assertIn('v-if="!isDisplay" class="topnav"', read("shell/AppShell.vue"))
        services = read("home/ServicesPane.vue")
        self.assertIn("const readOnly = computed(() => Boolean(props.user.display))", services)
        self.assertIn("if (readOnly.value) return", services)

    def test_host_key_trust_uses_the_fingerprint_seen_on_the_host(self):
        nodes = read("admin/pages/NodesPage.vue")
        self.assertIn("verify.typed.trim() === verify.probe.fingerprint", nodes)
        self.assertIn("{ fingerprint: verify.typed.trim() }", nodes)
        self.assertIn("no-copy", nodes)


class HomeTests(unittest.TestCase):
    def test_layout_is_saved_per_device_with_conflict_detection(self):
        services = read("home/ServicesPane.vue")
        self.assertIn("/api/layouts/desktop?device=${device.value}", services)
        self.assertIn("expected_updated_at", services)
        self.assertIn("layout_conflict", services)

    def test_links_open_safely(self):
        self.assertIn('rel="noopener noreferrer"', read("home/ServicesPane.vue"))

    def test_the_split_can_be_dragged_and_used_with_the_keyboard(self):
        home = read("home/HomePage.vue")
        for part in ('role="separator"', "setPointerCapture", "ArrowRight", "@dblclick"):
            self.assertIn(part, home)

    def test_both_parts_scroll_by_themselves_on_every_screen(self):
        css = read("home/home.css")
        wide = css.split("@media (min-width: 1000px) and (min-aspect-ratio: 11/10) {", 1)[1].split("\n}\n", 1)[0]
        upright = css.split("@media (min-height: 560px) and (max-width: 999.98px), (min-height: 560px) and (max-aspect-ratio: 11/10) {", 1)[1].split("\n}\n", 1)[0]
        for block in (wide, upright):
            self.assertRegex(block, r"\.is-home \{ height: 100vh; height: 100dvh;")
            self.assertRegex(block, r"\.pane \{[^}]*overflow: hidden auto;")
            self.assertIn(".divider { display: grid;", block)
        self.assertIn("phoneSplit", read("home/HomePage.vue"))

    def test_dragging_works_with_a_finger(self):
        self.assertIn("touch-action: none", read("home/home.css"))

    def test_full_screen_keeps_the_screen_on(self):
        services = read("home/ServicesPane.vue")
        self.assertIn("navigator.wakeLock.request('screen')", services)
        self.assertIn("requestFullscreen", services)


class MotionTests(unittest.TestCase):
    def test_motion_stops_when_it_should(self):
        base = read("design/base.css")
        self.assertIn(':root[data-motion="off"] .app *', base)
        self.assertIn(":root[data-paused] .app *", base)
        self.assertIn(':root[data-motion="soft"] .backdrop *', base)
        appearance = read("lib/appearance.js")
        self.assertIn("(prefers-reduced-motion: reduce)", appearance)
        self.assertIn("reducedMotion.value ? 'off'", appearance)
        self.assertIn("visibilitychange", appearance)

    def test_only_working_services_move(self):
        tile = read("home/ServiceTile.vue")
        self.assertIn('v-if="info.active" class="tile-frame', tile)
        self.assertIn("active: running &&", read("home/tile.js"))


class CompatibilityTests(unittest.TestCase):
    def test_startup_code_avoids_apis_missing_on_older_tablets(self):
        for path in sources():
            text = path.read_text(encoding="utf-8")
            for name in ("Object.hasOwn(", "structuredClone("):
                self.assertNotIn(name, text, path.name)
            self.assertNotRegex(text, r"/[^/\n]*\(\?<[=!][^/\n]*/", f"{path.name}: older Safari cannot parse lookbehind")

    def test_phone_tap_targets(self):
        self.assertIn(".admin-button, .admin-button.small, .admin-segmented button, .wb-tabs button { min-height: 40px; }", read("admin/admin.css"))
        self.assertIn(".primary.small, .ghost.small, .danger.small, .segmented button { min-height: 40px; }", read("design/shell.css"))
        self.assertIn("@media (max-width: 760px) { .lang-switch button { min-height: 40px; } }", read("components/LanguageSwitch.vue"))


class BuildTests(unittest.TestCase):
    def test_frontend_is_built_once_for_all_platforms(self):
        self.assertIn("FROM --platform=$BUILDPLATFORM node:${NODE_VERSION} AS frontend-build", (ROOT / "Dockerfile").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
