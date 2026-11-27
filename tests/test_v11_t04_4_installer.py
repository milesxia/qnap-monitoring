from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve()
CANDIDATES = [parent / "apply_v11_t04_4.py" for parent in HERE.parents]
CANDIDATES.extend(parent / "qnap-monitoring-v11-t04-4-compose-service-ops" / "apply_v11_t04_4.py" for parent in HERE.parents)
SCRIPT = next((candidate for candidate in CANDIDATES if candidate.is_file()), None)
if SCRIPT is None:
    raise unittest.SkipTest("Cannot locate apply_v11_t04_4.py for installer tests: legacy delivery package is not in this checkout")
PACKAGE = SCRIPT.parent
SPEC = importlib.util.spec_from_file_location("apply_v11_t04_4", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MODULE)


class ComposeServiceInstallerTests(unittest.TestCase):
    def test_main_merge_adds_service_module_and_task_handlers_idempotently(self):
        source = """from app.services.compose_operations import ComposeProjectOperations
async def lifespan(app):
    app.state.compose_operations.register(app.state.docker_tasks)
"""
        merged = MODULE.merge_main(source)
        self.assertIn("from app.services.compose_service_operations import ComposeServiceOperations", merged)
        self.assertIn("ComposeServiceOperations.from_environment(app.state.compose_operations)", merged)
        self.assertIn("app.state.compose_service_operations.register(app.state.docker_tasks)", merged)
        self.assertEqual(MODULE.merge_main(merged), merged)

    def test_main_merge_preserves_indentation(self):
        source = """from app.services.compose_operations import ComposeProjectOperations
async def lifespan(app):
        app.state.compose_operations.register(app.state.docker_tasks)
"""
        merged = MODULE.merge_main(source)
        compile(merged, "main.py", "exec")
        self.assertIn("        app.state.compose_service_operations.register(app.state.docker_tasks)", merged)

    def test_main_merge_rejects_partial_initialization(self):
        source = """from app.services.compose_operations import ComposeProjectOperations
app.state.compose_operations.register(app.state.docker_tasks)
app.state.compose_service_operations = object()
"""
        with self.assertRaises(RuntimeError):
            MODULE.merge_main(source)

    def test_compose_api_merge_adds_service_router_after_lifecycle_router(self):
        source = """from fastapi import APIRouter
router = APIRouter(prefix="/api/compose")
from app.api.compose_operations import router as compose_operations_router
router.include_router(compose_operations_router)
"""
        merged = MODULE.merge_compose_api(source)
        self.assertIn("from app.api.compose_services import router as compose_services_router", merged)
        self.assertIn("router.include_router(compose_services_router)", merged)
        self.assertEqual(MODULE.merge_compose_api(merged), merged)

    def test_compose_api_merge_rejects_partial_router(self):
        source = """from fastapi import APIRouter
router = APIRouter(prefix="/api/compose")
from app.api.compose_operations import router as compose_operations_router
router.include_router(compose_operations_router)
from app.api.compose_services import router as compose_services_router
"""
        with self.assertRaises(RuntimeError):
            MODULE.merge_compose_api(source)

    def _fixture_root(self, root: Path) -> None:
        (root / "app/api").mkdir(parents=True)
        (root / "app/services").mkdir(parents=True)
        (root / "app/auth").mkdir(parents=True)
        (root / "tests").mkdir(parents=True)
        (root / "requirements.txt").write_text("fastapi==0.116.1\nPyYAML==6.0.3\n", encoding="utf-8")
        (root / "app/main.py").write_text(
            "from app.services.compose_operations import ComposeProjectOperations\n"
            "app.state.compose_operations = ComposeProjectOperations.from_environment(None, None, None)\n"
            "app.state.compose_operations.register(app.state.docker_tasks)\n"
            "app.include_router(compose.router)\n",
            encoding="utf-8",
        )
        (root / "app/api/compose.py").write_text(
            "from fastapi import APIRouter\n"
            "router = APIRouter(prefix=\"/api/compose\")\n"
            "from app.api.compose_operations import router as compose_operations_router\n"
            "router.include_router(compose_operations_router)\n",
            encoding="utf-8",
        )
        anchors = {
            "app/services/compose_discovery.py": "class ComposeProjectDiscovery: pass\n",
            "app/services/compose_editor.py": "class ComposeProjectEditor: pass\n",
            "app/services/compose_operations.py": (
                "class ComposeProjectOperations:\n"
                "    def _require_engine(self): pass\n"
                "    def _resolve_target(self): pass\n"
                "    def _compose_base(self): pass\n"
                "    def _run_cli(self): pass\n"
                "    def _is_protected(self): pass\n"
            ),
            "app/services/docker_tasks.py": "class DockerTaskManager:\n    def register_handler(self): pass\n",
            "app/services/docker_engine.py": "mutations_enabled = False\n",
            "app/auth/dependencies.py": "def require_role(value): pass\n",
        }
        for relative, content in anchors.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")

    def test_build_changes_merges_integrations_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self._fixture_root(root)
            changes = MODULE.build_changes(root, PACKAGE)
            self.assertIn(root / "app/main.py", changes)
            self.assertIn(root / "app/api/compose.py", changes)
            self.assertIn(root / "app/services/compose_service_operations.py", changes)
            for target, content in changes.items():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
            self.assertEqual(MODULE.build_changes(root, PACKAGE), {})

    def test_build_changes_refuses_to_overwrite_different_existing_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self._fixture_root(root)
            target = root / "app/services/compose_service_operations.py"
            target.write_text("local user code\n", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                MODULE.build_changes(root, PACKAGE)


if __name__ == "__main__":
    unittest.main()
