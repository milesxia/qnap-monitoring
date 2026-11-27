"""Regression: the SPA fallback must not shadow API GET routes.

GET /{path:path} answers every path. Routers included after it in
app/main.py (remote nodes, agent job polling, audit export) were
unreachable at runtime and returned 404.
"""
from __future__ import annotations

import re
import unittest

from fastapi.routing import APIRoute
from starlette.routing import Match

from app.main import app, spa


def _concrete(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "sample", path)


class SpaFallbackOrderTests(unittest.TestCase):
    def test_spa_fallback_is_the_last_http_route(self):
        http_routes = [route for route in app.router.routes if isinstance(route, APIRoute)]
        self.assertIs(http_routes[-1].endpoint, spa)

    def test_every_api_get_route_resolves_before_the_fallback(self):
        checked = 0
        for route in app.router.routes:
            if not isinstance(route, APIRoute) or route.endpoint is spa:
                continue
            if "GET" not in route.methods or not route.path.startswith("/api/"):
                continue
            path = _concrete(route.path)
            scope = {"type": "http", "method": "GET", "path": path, "root_path": "", "headers": []}
            first = next(item for item in app.router.routes if item.matches(scope)[0] == Match.FULL)
            self.assertIsNot(getattr(first, "endpoint", None), spa, path)
            checked += 1
        self.assertGreater(checked, 50)


if __name__ == "__main__":
    unittest.main()
