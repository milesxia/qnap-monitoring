from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path


HERE = Path(__file__).resolve()
CANDIDATES = [parent / "apply_v11_t04_1.py" for parent in HERE.parents]
CANDIDATES.extend(parent / "qnap-monitoring-v11-t04-1-compose-discovery" / "apply_v11_t04_1.py" for parent in HERE.parents)
INSTALLER = next((item for item in CANDIDATES if item.is_file()), None)
if INSTALLER is None:
    raise unittest.SkipTest("Cannot locate Task 12 installer for regression tests: legacy delivery package is not in this checkout")
PACKAGE = INSTALLER.parent
SPEC = importlib.util.spec_from_file_location("apply_v11_t04_1", INSTALLER)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("Cannot load Task 12 installer for regression tests")
INSTALLER_MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(INSTALLER_MODULE)


class ComposeDiscoveryInstallerTests(unittest.TestCase):
    def test_main_merge_adds_router_and_is_idempotent(self):
        source = (
            "from fastapi import FastAPI\n"
            "from app.api import auth, dashboard, docker, history, system, users\n"
            "app = FastAPI()\n"
            "app.include_router(auth.router)\n"
            "app.include_router(docker.router)\n"
            "app.include_router(history.router)\n"
        )
        merged = INSTALLER_MODULE.merge_main(source)
        self.assertIn("from app.api import auth, dashboard, docker, history, system, users, compose", merged)
        self.assertIn("app.include_router(compose.router)", merged)
        self.assertEqual(INSTALLER_MODULE.merge_main(merged), merged)

    def test_main_merge_refuses_missing_docker_router_anchor(self):
        source = "from app.api import auth, docker\napp = FastAPI()\n"
        with self.assertRaisesRegex(RuntimeError, "docker.router"):
            INSTALLER_MODULE.merge_main(source)

    def test_build_changes_preserves_existing_docker_sources(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            package = PACKAGE
            (root / "app/api").mkdir(parents=True)
            (root / "app/services").mkdir(parents=True)
            (root / "app/auth").mkdir(parents=True)
            (root / "tests").mkdir()
            main = (
                "from fastapi import FastAPI\n"
                "from app.api import auth, dashboard, docker, history, system, users\n"
                "app = FastAPI()\n"
                "app.include_router(docker.router)\n"
            )
            (root / "app/main.py").write_text(main, encoding="utf-8")
            engine = "class DockerEngineClient:\n    def list_containers(self, limit=100):\n        return {}\n"
            (root / "app/services/docker_engine.py").write_text(engine, encoding="utf-8")
            (root / "app/auth/dependencies.py").write_text("def require_role(name):\n    return name\n", encoding="utf-8")
            changes = INSTALLER_MODULE.build_changes(root, package)
            changed = {str(path.relative_to(root)) for path in changes}
            self.assertIn("app/main.py", changed)
            self.assertIn("app/api/compose.py", changed)
            self.assertIn("app/services/compose_discovery.py", changed)
            self.assertNotIn("app/services/docker_engine.py", changed)
            self.assertNotIn("app/api/docker.py", changed)


if __name__ == "__main__":
    unittest.main()
