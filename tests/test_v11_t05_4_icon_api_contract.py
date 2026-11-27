from __future__ import annotations

import ast
from pathlib import Path
import unittest

API = Path(__file__).resolve().parents[1] / "app" / "api" / "navigation_icons.py"


class IconApiContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = API.read_text(encoding="utf-8")
        cls.tree = ast.parse(cls.source)

    def test_router_uses_navigation_icons_subpath(self):
        text = self.source
        self.assertIn('APIRouter(prefix="/icons"', text)

    def test_required_catalog_and_remote_routes_exist(self):
        routes = []
        for node in ast.walk(self.tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for decorator in node.decorator_list:
                    if isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute):
                        if decorator.func.attr in {"get", "post", "put", "delete"} and decorator.args:
                            arg = decorator.args[0]
                            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                                routes.append((decorator.func.attr.upper(), arg.value))
        expected = {
            ("GET", "/catalog"), ("GET", "/categories"), ("GET", "/suggest"),
            ("GET", "/assets/builtin/{icon_id}"), ("GET", "/assets/cache/{cache_id}"),
            ("GET", "/iconify/collections"), ("GET", "/iconify/search"),
            ("GET", "/iconify/collection/{prefix}"), ("POST", "/import/iconify"),
            ("POST", "/import/url"), ("POST", "/import/favicon"), ("POST", "/upload"),
            ("PUT", "/cards/{card_id}"),
        }
        self.assertTrue(expected.issubset(set(routes)), expected - set(routes))

    def test_external_fetch_is_server_side_and_uses_safe_fetcher(self):
        self.assertIn("SafeIconFetcher", self.source)
        self.assertIn("sanitize_icon", self.source)
        self.assertIn("discover_favicon", self.source)
        self.assertIn("validate_remote_url", self.source)
        self.assertIn("MAX_UPLOAD_BYTES = 512 * 1024", self.source)

    def test_mutating_routes_are_admin_protected(self):
        protected = {"set_iconify_provider", "import_iconify_icon", "import_icon_url", "import_website_favicon", "upload_icon", "delete_cached_icon", "assign_card_icon"}
        nodes = {node.name: node for node in self.tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
        for name in protected:
            self.assertIn(name, nodes)
            source = ast.get_source_segment(self.source, nodes[name]) or ""
            self.assertIn('require_role("admin")', source, name)

    def test_card_icon_reference_is_stable_and_not_container_id(self):
        self.assertIn('"builtin:" + item["id"]', self.source)
        self.assertIn('"cache:"', (Path(__file__).resolve().parents[1] / "app" / "storage" / "navigation_icon_db.py").read_text(encoding="utf-8"))
        self.assertNotIn("container_id", ast.get_source_segment(self.source, next(n for n in self.tree.body if isinstance(n, ast.FunctionDef) and n.name == "assign_card_icon")))


if __name__ == "__main__":
    unittest.main()
