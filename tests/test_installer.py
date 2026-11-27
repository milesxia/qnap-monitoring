from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "apply_v11_t06_1.py"
if not SCRIPT.is_file():
    raise unittest.SkipTest("apply_v11_t06_1.py: legacy delivery package is not in this checkout")
SPEC = importlib.util.spec_from_file_location("t06_1_installer", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MODULE)


class AutomationInstallerMergeTests(unittest.TestCase):
    def test_merge_preserves_existing_fastapi_lifespan(self):
        source = '''from fastapi import FastAPI\nfrom contextlib import asynccontextmanager\n\n@asynccontextmanager\nasync def lifespan(app):\n    app.state.ready = True\n    yield\n\napp = FastAPI(lifespan=lifespan)\napp.include_router(docker.router)\n'''
        merged = MODULE.merge_main_source(source)
        self.assertIn("_qnap_original_lifespan_context = app.router.lifespan_context", merged)
        self.assertIn("app.router.lifespan_context = _qnap_automation_lifespan", merged)
        self.assertIn("app.include_router(automation_router)", merged)
        self.assertIn("app.state.ready = True", merged)

    def test_merge_is_idempotent(self):
        source = "from fastapi import FastAPI\napp = FastAPI()\napp.include_router(docker.router)\n"
        once = MODULE.merge_main_source(source)
        twice = MODULE.merge_main_source(once)
        self.assertEqual(once, twice)

    def test_partial_router_integration_is_rejected(self):
        source = "from fastapi import FastAPI\nfrom app.api.automation import router as automation_router\napp = FastAPI()\n"
        with self.assertRaises(RuntimeError):
            MODULE.merge_main_source(source)

    def test_missing_fastapi_app_is_rejected(self):
        with self.assertRaises(RuntimeError):
            MODULE.merge_main_source("from fastapi import FastAPI\nrouter = APIRouter()\n")


if __name__ == "__main__":
    unittest.main()
