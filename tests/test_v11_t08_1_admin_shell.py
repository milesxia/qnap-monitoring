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
        grouped = re.findall(r"'([a-z]+)'", " ".join(re.findall(r"items: \[([^\]]*)\]", modules_js)))
        self.assertEqual(len(keys), 10)
        self.assertEqual(sorted(keys), sorted(grouped))
        self.assertEqual(len(grouped), len(set(grouped)))

    def test_overview_only_calls_existing_backend_get_routes(self):
        paths = sorted(set(re.findall(r"'(/api/[^']+)'", _read("admin/AdminOverview.vue"))))
        self.assertGreaterEqual(len(paths), 10)
        patterns = _backend_get_patterns()
        self.assertEqual([path for path in paths if not any(p.match(path) for p in patterns)], [])


if __name__ == "__main__":
    unittest.main()
