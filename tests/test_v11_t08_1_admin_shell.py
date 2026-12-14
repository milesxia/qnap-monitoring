"""T08.1 phase 1: admin shell contract.

Static checks that keep the router, the dashboard entry point and the
overview's API calls consistent with the backend. Rendering is checked
separately in a headless browser.
"""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

from fastapi.routing import APIRoute

from app.main import app

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "frontend" / "src"


def _read(rel: str) -> str:
    return (SRC / rel).read_text(encoding="utf-8")


def _backend_get_patterns() -> list[re.Pattern]:
    patterns = []
    for route in app.router.routes:
        if isinstance(route, APIRoute) and "GET" in route.methods and route.path.startswith("/api/"):
            patterns.append(re.compile("^" + re.sub(r"\{[^}]+\}", "[^/]+", route.path) + "$"))
    return patterns


def _client_regex(raw: str) -> re.Pattern:
    parts = re.split(r"(\$\{[^}]+\})", raw.split("?")[0])
    return re.compile("^" + "".join("[^/]+" if part.startswith("${") else re.escape(part) for part in parts) + "$")


class AdminShellContractTests(unittest.TestCase):
    def test_router_serves_dashboard_and_lazy_admin_routes(self):
        self.assertIn(".use(router)", _read("main.js"))
        router_js = _read("router.js")
        self.assertIn("createWebHistory", router_js)
        self.assertRegex(router_js, r"path: '/', name: 'dashboard', component: DashboardApp")
        self.assertIn("path: '/admin'", router_js)
        self.assertIn("import('./admin/AdminShell.vue')", router_js)

    def test_vue_router_is_a_locked_dependency(self):
        package = json.loads((ROOT / "frontend" / "package.json").read_text(encoding="utf-8"))
        lock = json.loads((ROOT / "frontend" / "package-lock.json").read_text(encoding="utf-8"))
        self.assertIn("vue-router", package["dependencies"])
        self.assertIn("node_modules/vue-router", lock["packages"])

    def test_dashboard_entry_is_limited_to_operators(self):
        app_vue = _read("App.vue")
        entries = re.findall(r'v-if="canOperate"[^>]*@click="\$router\.push\(\'/admin\'\)"', app_vue)
        self.assertEqual(len(entries), 2, "expected a top-bar entry and a mobile bottom-nav entry")
        self.assertIn("'has-admin-entry': canOperate", app_vue)

    def test_every_module_is_in_exactly_one_navigation_group(self):
        modules_js = _read("admin/modules.js")
        keys = re.findall(r"\{ key: '([a-z]+)'", modules_js)
        sidebar = modules_js.split("export const ADMIN_GROUPS", 1)[1].split("export const OVERVIEW_GROUPS", 1)[0]
        grouped = re.findall(r"'([a-z]+)'", " ".join(re.findall(r"items: \[([^\]]*)\]", sidebar)))
        self.assertEqual(len(keys), 16)
        self.assertEqual(sorted(keys), sorted(grouped))
        self.assertEqual(len(grouped), len(set(grouped)))
        overview = modules_js.split("export const OVERVIEW_GROUPS", 1)[1]
        self.assertLessEqual(set(re.findall(r"'([a-z]+)'", " ".join(re.findall(r"items: \[([^\]]*)\]", overview)))), set(keys))

    def test_overview_only_calls_existing_backend_get_routes(self):
        paths = sorted(set(re.findall(r"'(/api/[^']+)'", _read("admin/AdminOverview.vue"))))
        self.assertGreaterEqual(len(paths), 10)
        patterns = _backend_get_patterns()
        self.assertEqual([path for path in paths if not any(p.match(path) for p in patterns)], [])

    def test_every_admin_api_call_maps_to_a_backend_route(self):
        calls = set()
        files = [path for folder in ("admin", "lib", "desktop", "theme") for pattern in ("*.vue", "*.js") for path in (SRC / folder).rglob(pattern)]
        for file in files:
            calls.update(re.findall(r"[`'\"](/api/[^`'\"\s]*)", file.read_text(encoding="utf-8")))
        self.assertGreater(len(calls), 25)
        api_paths = [getattr(route, "path", "") for route in app.router.routes if getattr(route, "path", "").startswith("/api/")]
        samples = [re.sub(r"\{[^}]+\}", "PARAM", path) for path in api_paths]
        # A client path may also fill a route parameter with a fixed value (".../builtin/service").
        route_patterns = [re.compile("^" + re.sub(r"\\\{[^}]+\\\}", "[^/]+", re.escape(path)) + "$") for path in api_paths]

        def known(raw):
            concrete = re.sub(r"\$\{[^}]+\}", "x", raw.split("?")[0])
            return any(_client_regex(raw).match(sample) for sample in samples) or any(pattern.match(concrete) for pattern in route_patterns)

        missing = sorted(raw for raw in calls if not known(raw))
        self.assertEqual(missing, [])

    def test_module_pages_are_lazy_loaded(self):
        router_js = _read("router.js")
        for page in ("DockerPage", "NodesPage", "UsersPage", "NotificationsPage", "SystemPage", "SecurityPage", "ComposePage", "NavigationPage", "IntegrationsPage", "AutomationPage"):
            self.assertIn(f"import('./admin/pages/{page}.vue')", router_js)

    def test_host_key_trust_uses_the_fingerprint_seen_on_the_host(self):
        nodes = _read("admin/pages/NodesPage.vue")
        self.assertIn("verify.typed.trim() === verify.probe.fingerprint", nodes)
        self.assertIn("{ fingerprint: verify.typed.trim() }", nodes)
        self.assertIn("no-copy", nodes)


    def test_every_admin_module_has_its_own_page(self):
        pages = {key: page or key for key, page in re.findall(r"\{ key: '([a-z]+)'(?:, path: '[a-z-]+')?(?:, page: '([a-z]+)')?", _read("admin/modules.js"))}
        routed = re.findall(r"^  ([a-z]+): \(\) => import\('./admin/pages/", _read("router.js"), re.M)
        self.assertEqual(len(pages), 16)
        self.assertEqual(sorted(key for key, page in pages.items() if page not in routed), [])


if __name__ == "__main__":
    unittest.main()
