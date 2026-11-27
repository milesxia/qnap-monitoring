from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve()
CANDIDATES = [parent / "apply_v11_t04_3.py" for parent in HERE.parents]
CANDIDATES.extend(parent / "qnap-monitoring-v11-t04-3-compose-lifecycle" / "apply_v11_t04_3.py" for parent in HERE.parents)
SCRIPT = next((candidate for candidate in CANDIDATES if candidate.is_file()), None)
if SCRIPT is None:
    raise unittest.SkipTest("Cannot locate apply_v11_t04_3.py for installer tests: legacy delivery package is not in this checkout")
PACKAGE = SCRIPT.parent
SPEC = importlib.util.spec_from_file_location("apply_v11_t04_3", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MODULE)


class ComposeLifecycleInstallerMergeTests(unittest.TestCase):
    def test_main_merge_adds_services_and_task_registration_idempotently(self):
        source = """from app.services.docker_network_volume_ops import DockerNetworkVolumeOperations
app.state.docker_network_volume_operations.register(app.state.docker_tasks)
"""
        merged = MODULE.merge_main(source)
        self.assertIn("from app.services.compose_operations import ComposeProjectOperations", merged)
        self.assertIn("ComposeProjectOperations.from_environment(app.state.docker_engine, app.state.compose_discovery, app.state.compose_editor)", merged)
        self.assertIn("app.state.compose_operations.register(app.state.docker_tasks)", merged)
        self.assertEqual(MODULE.merge_main(merged), merged)

    def test_main_merge_preserves_lifespan_indentation(self):
        source = """from app.services.docker_network_volume_ops import DockerNetworkVolumeOperations
async def lifespan(app):
    app.state.docker_network_volume_operations.register(app.state.docker_tasks)
"""
        merged = MODULE.merge_main(source)
        compile(merged, "main.py", "exec")
        self.assertIn("    app.state.compose_operations.register(app.state.docker_tasks)", merged)

    def test_main_merge_rejects_partial_initialization(self):
        source = """from app.services.docker_network_volume_ops import DockerNetworkVolumeOperations
app.state.docker_network_volume_operations.register(app.state.docker_tasks)
app.state.compose_operations = object()
"""
        with self.assertRaises(RuntimeError):
            MODULE.merge_main(source)

    def test_compose_api_merge_adds_operations_router_after_editor_router(self):
        source = """from fastapi import APIRouter
router = APIRouter(prefix=\"/api/compose\")
from app.api.compose_editor import router as compose_editor_router
router.include_router(compose_editor_router)
"""
        merged = MODULE.merge_compose_api(source)
        self.assertIn("from app.api.compose_operations import router as compose_operations_router", merged)
        self.assertIn("router.include_router(compose_operations_router)", merged)
        self.assertEqual(MODULE.merge_compose_api(merged), merged)

    def test_compose_api_merge_rejects_partial_router_registration(self):
        source = """from fastapi import APIRouter
router = APIRouter(prefix=\"/api/compose\")
from app.api.compose_editor import router as compose_editor_router
router.include_router(compose_editor_router)
from app.api.compose_operations import router as compose_operations_router
"""
        with self.assertRaises(RuntimeError):
            MODULE.merge_compose_api(source)

    def _fixture_root(self, root: Path) -> None:
        (root / "app/api").mkdir(parents=True)
        (root / "app/services").mkdir(parents=True)
        (root / "app/auth").mkdir(parents=True)
        (root / "requirements.txt").write_text("fastapi==0.116.1\nPyYAML==6.0.3\n", encoding="utf-8")
        (root / "app/main.py").write_text(
            "from app.services.docker_network_volume_ops import DockerNetworkVolumeOperations\n"
            "from app.services.docker_engine import DockerEngineClient\n"
            "from app.services.docker_tasks import DockerTaskManager\n"
            "app.state.docker_engine = DockerEngineClient.from_environment()\n"
            "app.state.docker_tasks = DockerTaskManager(settings.app_db)\n"
            "app.state.docker_network_volume_operations.register(app.state.docker_tasks)\n"
            "app.include_router(compose.router)\n",
            encoding="utf-8",
        )
        (root / "app/api/compose.py").write_text(
            "from fastapi import APIRouter\n"
            "from app.services.compose_discovery import ComposeProjectDiscovery\n"
            "router = APIRouter(prefix=\"/api/compose\")\n"
            "from app.api.compose_editor import router as compose_editor_router\n"
            "router.include_router(compose_editor_router)\n",
            encoding="utf-8",
        )
        (root / "app/services/compose_discovery.py").write_text("class ComposeProjectDiscovery: pass\n", encoding="utf-8")
        (root / "app/services/compose_editor.py").write_text(
            "class ComposeProjectEditor: pass\n"
            "def validate_compose_yaml(value): return {}\n"
            "def _compose_cli_command(): return []\n"
            "def read_yaml(self): return {}\n",
            encoding="utf-8",
        )
        (root / "app/services/docker_tasks.py").write_text("class DockerTaskManager:\n    def register_handler(self): pass\n", encoding="utf-8")
        (root / "app/services/docker_engine.py").write_text("mutations_enabled = False\n", encoding="utf-8")
        (root / "app/auth/dependencies.py").write_text("def require_role(value): pass\n", encoding="utf-8")

    def test_build_changes_merges_existing_integrations_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self._fixture_root(root)
            changes = MODULE.build_changes(root, PACKAGE)
            self.assertIn(root / "app/main.py", changes)
            self.assertIn(root / "app/api/compose.py", changes)
            self.assertIn(root / "app/services/compose_operations.py", changes)
            for target, content in changes.items():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
            self.assertEqual(MODULE.build_changes(root, PACKAGE), {})

    def test_build_changes_refuses_to_overwrite_different_existing_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self._fixture_root(root)
            target = root / "app/services/compose_operations.py"
            target.write_text("local user code\n", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                MODULE.build_changes(root, PACKAGE)


if __name__ == "__main__":
    unittest.main()
