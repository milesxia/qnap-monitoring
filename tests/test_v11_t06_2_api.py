from __future__ import annotations

import sys
import tempfile
import types
import unittest
from pathlib import Path

if "app.config" not in sys.modules:
    config_module = types.ModuleType("app.config")
    config_module.settings = types.SimpleNamespace(app_db=Path(tempfile.gettempdir()) / "qnap-t062-api-test.db")
    sys.modules["app.config"] = config_module
if "app.auth.dependencies" not in sys.modules:
    auth_module = types.ModuleType("app.auth.dependencies")
    auth_module.require_role = lambda role: (lambda: {"id": 1, "role": role})
    sys.modules["app.auth.dependencies"] = auth_module

from app.api.automation_updates import router


class T062ApiContractTests(unittest.TestCase):
    def test_mirror_and_bulk_update_routes_are_registered(self):
        routes = {(route.path, tuple(sorted(route.methods or []))) for route in router.routes}
        expected = {
            ("/api/automation/registry-mirrors", ("GET",)),
            ("/api/automation/registry-mirrors/custom", ("POST",)),
            ("/api/automation/registry-mirrors/custom/{mirror_id}", ("DELETE",)),
            ("/api/automation/registry-mirrors/{mirror_id}/probe", ("POST",)),
            ("/api/automation/images/pull-with-mirror", ("POST",)),
            ("/api/automation/update-plans/batch-apply", ("POST",)),
        }
        self.assertTrue(expected.issubset(routes))

    def test_preview_body_keeps_direct_mode_optional(self):
        from app.api.automation_updates import UpdatePreviewBody
        self.assertIsNone(UpdatePreviewBody().mirror_id)
        self.assertEqual(UpdatePreviewBody(mirror_id="1ms").mirror_id, "1ms")


if __name__ == "__main__":
    unittest.main()
