from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve()
CANDIDATES = [parent / "apply_v11_t04_2.py" for parent in HERE.parents]
CANDIDATES.extend(parent / "qnap-monitoring-v11-t04-2-compose-editor" / "apply_v11_t04_2.py" for parent in HERE.parents)
INSTALLER = next((item for item in CANDIDATES if item.is_file()), None)
if INSTALLER is None:
    raise unittest.SkipTest("Cannot locate Task 13 installer for regression tests: legacy delivery package is not in this checkout")
SPEC = importlib.util.spec_from_file_location("apply_v11_t04_2", INSTALLER)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("Cannot load Task 13 installer for regression tests")
INSTALLER_MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(INSTALLER_MODULE)
PACKAGE = INSTALLER.parent


class ComposeEditorInstallerTests(unittest.TestCase):
    def test_compose_router_merge_is_idempotent(self):
        source = (
            "from fastapi import APIRouter\n"
            'router = APIRouter(prefix="/api/compose", tags=["compose-projects"])\n'
            "@router.get('/projects')\ndef list_projects():\n    return {}\n"
        )
        merged = INSTALLER_MODULE.merge_compose_api(source)
        self.assertIn("compose_editor_router", merged)
        self.assertEqual(INSTALLER_MODULE.merge_compose_api(merged), merged)

    def test_requirements_merge_is_idempotent(self):
        source = "fastapi==0.116.1\nuvicorn==0.35.0\n"
        merged = INSTALLER_MODULE.merge_requirements(source)
        self.assertIn("PyYAML==6.0.3", merged)
        self.assertEqual(INSTALLER_MODULE.merge_requirements(merged), merged)

    def test_build_changes_preserves_t04_1_and_adds_editor(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for rel in ("app/api", "app/services", "app/auth", "tests"):
                (root / rel).mkdir(parents=True, exist_ok=True)
            (root / "app/api/compose.py").write_text(
                'from fastapi import APIRouter\n'
                'from app.services.compose_discovery import ComposeProjectDiscovery\n'
                'router = APIRouter(prefix="/api/compose", tags=["compose-projects"])\n',
                encoding="utf-8",
            )
            (root / "app/services/compose_discovery.py").write_text(
                "class ComposeProjectDiscovery:\n    pass\n", encoding="utf-8"
            )
            (root / "app/auth/dependencies.py").write_text(
                "def require_role(name):\n    return name\n", encoding="utf-8"
            )
            (root / "app/main.py").write_text("app.include_router(compose.router)\n", encoding="utf-8")
            (root / "requirements.txt").write_text("fastapi==0.116.1\n", encoding="utf-8")
            changes = INSTALLER_MODULE.build_changes(root, PACKAGE)
            changed = {str(path.relative_to(root)) for path in changes}
            self.assertIn("app/api/compose.py", changed)
            self.assertIn("requirements.txt", changed)
            self.assertIn("app/services/compose_editor.py", changed)
            self.assertIn("app/api/compose_editor.py", changed)
            self.assertNotIn("app/api/docker.py", changed)
            self.assertNotIn("app/main.py", changed)

    def test_different_existing_payload_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "app/services").mkdir(parents=True)
            (root / "app/services/compose_editor.py").write_text("user file", encoding="utf-8")
            (root / "app/api").mkdir(parents=True)
            (root / "app/api/compose.py").write_text(
                'from fastapi import APIRouter\n'
                'from app.services.compose_discovery import ComposeProjectDiscovery\n'
                'router = APIRouter(prefix="/api/compose")\n', encoding="utf-8"
            )
            (root / "app/services/compose_discovery.py").write_text(
                "class ComposeProjectDiscovery:\n    pass\n", encoding="utf-8"
            )
            (root / "app/auth").mkdir(parents=True)
            (root / "app/auth/dependencies.py").write_text("def require_role(x): return x\n", encoding="utf-8")
            (root / "app/main.py").write_text("app.include_router(compose.router)\n", encoding="utf-8")
            (root / "requirements.txt").write_text("fastapi==0.116.1\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "different content"):
                INSTALLER_MODULE.build_changes(root, PACKAGE)


if __name__ == "__main__":
    unittest.main()
