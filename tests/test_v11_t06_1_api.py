from __future__ import annotations

import sys
import types
import unittest


# The test suite runs inside the full application in Codespaces. These stubs make
# the route contract test independently executable in a lightweight test runner.
if "app.auth.dependencies" not in sys.modules:
    auth = types.ModuleType("app.auth.dependencies")
    auth.current_user = lambda: {"id": 1, "role": "admin"}
    auth.require_role = lambda role: (lambda: {"id": 1, "role": "admin"})
    sys.modules["app.auth.dependencies"] = auth

from app.api.automation import router


class AutomationApiContractTests(unittest.TestCase):
    def test_schedule_crud_and_history_routes_exist(self):
        routes = {(route.path, tuple(sorted(route.methods or []))) for route in router.routes}
        self.assertIn(("/api/automation/schedules", ("GET",)), routes)
        self.assertIn(("/api/automation/schedules", ("POST",)), routes)
        self.assertIn(("/api/automation/schedules/{schedule_id}", ("PATCH",)), routes)
        self.assertIn(("/api/automation/schedules/{schedule_id}", ("DELETE",)), routes)
        self.assertIn(("/api/automation/schedules/{schedule_id}/runs", ("GET",)), routes)

    def test_api_has_no_container_mutation_route(self):
        paths = [route.path for route in router.routes]
        self.assertFalse(any(path.endswith("/restart") for path in paths))


if __name__ == "__main__":
    unittest.main()
