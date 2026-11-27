from __future__ import annotations

import importlib.util
import tempfile
import unittest
import shutil
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PACKAGE_SCRIPT = ROOT / "qnap-monitoring-v11-t04-5-compose-log-stream" / "apply_v11_t04_5.py"
if not PACKAGE_SCRIPT.is_file():
    raise unittest.SkipTest("apply_v11_t04_5.py: legacy delivery package is not in this checkout")
SPEC = importlib.util.spec_from_file_location("apply_v11_t04_5", PACKAGE_SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MODULE)


class ComposeLogStreamInstallerTests(unittest.TestCase):
    def test_merge_adds_stream_router_without_replacing_existing_routes(self):
        source = (
            "from fastapi import APIRouter\n"
            "router = APIRouter(prefix='/api/compose')\n"
            "from app.api.compose_services import router as compose_services_router\n"
            "router.include_router(compose_services_router)\n"
        )
        merged = MODULE.merge_compose_api(source)
        self.assertIn("from app.api.compose_log_stream import router as compose_log_stream_router", merged)
        self.assertIn("router.include_router(compose_services_router)", merged)
        self.assertIn("router.include_router(compose_log_stream_router)", merged)

    def test_merge_is_idempotent(self):
        source = (
            "from fastapi import APIRouter\n"
            "router = APIRouter()\n"
            "from app.api.compose_services import router as compose_services_router\n"
            "router.include_router(compose_services_router)\n"
        )
        once = MODULE.merge_compose_api(source)
        self.assertEqual(MODULE.merge_compose_api(once), once)

    def test_partial_merge_is_refused(self):
        source = (
            "from fastapi import APIRouter\n"
            "router = APIRouter()\n"
            "from app.api.compose_services import router as compose_services_router\n"
            "router.include_router(compose_services_router)\n"
            "from app.api.compose_log_stream import router as compose_log_stream_router\n"
        )
        with self.assertRaises(RuntimeError):
            MODULE.merge_compose_api(source)

    def test_merge_requires_t044_service_router(self):
        with self.assertRaises(RuntimeError):
            MODULE.merge_compose_api("from fastapi import APIRouter\nrouter = APIRouter()\n")

    def test_payload_paths_are_declared(self):
        self.assertIn("app/services/compose_log_stream.py", MODULE.NEW_FILES)
        self.assertIn("app/api/compose_log_stream.py", MODULE.NEW_FILES)

    def test_build_changes_is_additive_and_idempotent(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            files = {
                "app/services/compose_service_operations.py": "class ComposeServiceOperations:\n    def _load_project(self): pass\n    def logs(self): pass\n    _redact_log_text = None\n",
                "app/services/compose_operations.py": "class ComposeProjectOperations:\n    def _resolve_target(self): pass\n    def _compose_base(self): pass\n    def _docker_environment(self): pass\n",
                "app/services/compose_discovery.py": "class ComposeProjectDiscovery: pass\n",
                "app/services/compose_editor.py": "class ComposeProjectEditor: pass\n",
                "app/services/docker_tasks.py": "def register_handler(self): pass\n",
                "app/auth/dependencies.py": "def require_role(role): pass\n",
                "app/main.py": "app.include_router(compose.router)\n",
                "app/api/compose.py": (
                    "from app.api.compose_services import router as compose_services_router\n"
                    "router.include_router(compose_services_router)\n"
                ),
            }
            for relative, content in files.items():
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
            changes = MODULE.build_changes(root, PACKAGE_SCRIPT.parent)
            self.assertIn(root / "app/api/compose.py", changes)
            self.assertIn(root / "app/services/compose_log_stream.py", changes)
            for target, content in changes.items():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
            self.assertEqual(MODULE.build_changes(root, PACKAGE_SCRIPT.parent), {})


if __name__ == "__main__":
    unittest.main()
