from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from app.services.compose_discovery import ComposeProjectDiscovery


class FakeEngine:
    def __init__(self, items=None, truncated=False, error=None):
        self.items = list(items or [])
        self.truncated = truncated
        self.error = error
        self.calls = 0

    def list_containers(self, limit=100):
        self.calls += 1
        if self.error:
            raise self.error
        return {"items": self.items[:limit], "count": min(len(self.items), limit), "truncated": self.truncated}


def container(project, service, state="running", working_dir="", name="demo", image="example/demo:1"):
    return {
        "id": "0123456789abcdef",
        "names": [name],
        "image": image,
        "state": state,
        "status": state,
        "labels": {
            "com.docker.compose.project": project,
            "com.docker.compose.service": service,
            "com.docker.compose.project.working_dir": working_dir,
        },
    }


class ComposeProjectDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name) / "share"
        self.root = self.base / "Container"
        self.root.mkdir(parents=True)

    def tearDown(self):
        self.temp.cleanup()

    def make_project(self, name, filename="compose.yaml"):
        directory = self.root / name
        directory.mkdir(parents=True, exist_ok=True)
        (directory / filename).write_text("services:\n  web:\n    image: example/web\n", encoding="utf-8")
        return directory

    def service(self, **kwargs):
        return ComposeProjectDiscovery(
            roots=[str(self.root)],
            share_base=self.base,
            cache_seconds=kwargs.pop("cache_seconds", 0),
            **kwargs,
        )

    def test_discovers_all_supported_compose_filenames(self):
        expected = {
            "compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml"
        }
        for index, filename in enumerate(sorted(expected)):
            self.make_project(f"project-{index}", filename)
        result = self.service().discover(FakeEngine())
        discovered = {item["compose_files"][0]["name"] for item in result["projects"]}
        self.assertEqual(discovered, expected)
        self.assertEqual(len(result["projects"]), 4)

    def test_reads_env_metadata_but_never_env_content(self):
        directory = self.make_project("secret-app")
        (directory / ".env").write_text("TOKEN=super-secret-value\n", encoding="utf-8")
        result = self.service().discover(FakeEngine())
        project = result["projects"][0]
        self.assertTrue(project["env_file"]["present"])
        self.assertFalse(project["env_file"]["content_exposed"])
        self.assertNotIn("super-secret-value", repr(result))

    def test_symlink_directories_and_compose_files_are_not_followed(self):
        outside = Path(self.temp.name) / "outside"
        outside.mkdir()
        (outside / "compose.yaml").write_text("services: {}\n", encoding="utf-8")
        try:
            (self.root / "escape").symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("symlink creation is not available")
        real = self.make_project("real")
        try:
            (real / "docker-compose.yml").symlink_to(outside / "compose.yaml")
        except OSError:
            pass
        result = self.service().discover(FakeEngine())
        names = {item["project_name"] for item in result["projects"]}
        self.assertEqual(names, {"real"})
        self.assertEqual(result["projects"][0]["compose_files"][0]["name"], "compose.yaml")

    def test_hidden_and_excluded_directories_are_skipped(self):
        self.make_project(".hidden")
        self.make_project("@Recycle")
        self.make_project("normal")
        result = self.service().discover(FakeEngine())
        self.assertEqual([item["project_name"] for item in result["projects"]], ["normal"])

    def test_container_labels_attach_services_and_status(self):
        directory = self.make_project("stack-a")
        engine = FakeEngine([
            container("stack-a", "web", "running", str(directory), "stack-a-web-1"),
            container("stack-a", "worker", "exited", str(directory), "stack-a-worker-1"),
        ])
        result = self.service().discover(engine)
        project = result["projects"][0]
        self.assertEqual(project["services"], ["web", "worker"])
        self.assertEqual(project["container_count"], 2)
        self.assertEqual(project["running_count"], 1)
        self.assertEqual(project["status"], "partial")

    def test_project_name_fallback_matches_compose_label(self):
        self.make_project("my-stack", "docker-compose.yml")
        engine = FakeEngine([container("my-stack", "api", "running", "", "my-stack-api-1")])
        result = self.service().discover(engine)
        self.assertEqual(result["projects"][0]["services"], ["api"])
        self.assertEqual(result["projects"][0]["status"], "running")

    def test_unavailable_engine_does_not_hide_filesystem_projects(self):
        self.make_project("offline-stack")
        result = self.service().discover(None)
        self.assertEqual(len(result["projects"]), 1)
        self.assertEqual(result["projects"][0]["status"], "unknown")
        self.assertEqual(result["scan"]["container_inventory"], "unavailable")

    def test_configured_root_symlink_inside_share_is_resolved_safely(self):
        self.make_project("linked-root")
        alias = self.base / "ContainerAlias"
        try:
            alias.symlink_to(self.root, target_is_directory=True)
        except OSError:
            self.skipTest("symlink creation is not available")
        service = ComposeProjectDiscovery(roots=[str(alias)], share_base=self.base, cache_seconds=0)
        result = service.discover(FakeEngine())
        self.assertEqual([item["project_name"] for item in result["projects"]], ["linked-root"])

    def test_empty_root_list_disables_discovery(self):
        self.make_project("disabled")
        result = ComposeProjectDiscovery(roots=[], share_base=self.base).discover(FakeEngine())
        self.assertFalse(result["configured"])
        self.assertEqual(result["projects"], [])

    def test_root_outside_share_is_rejected(self):
        outside = Path(self.temp.name) / "outside"
        outside.mkdir()
        (outside / "compose.yaml").write_text("services: {}\n", encoding="utf-8")
        service = ComposeProjectDiscovery(roots=[str(outside)], share_base=self.base, cache_seconds=0)
        result = service.discover(FakeEngine())
        self.assertEqual(result["projects"], [])
        self.assertEqual(result["warnings"][0]["code"], "compose_root_outside_share")

    def test_missing_root_returns_warning_without_crashing(self):
        missing = self.root / "missing"
        service = ComposeProjectDiscovery(roots=[str(missing)], share_base=self.base, cache_seconds=0)
        result = service.discover(FakeEngine())
        self.assertEqual(result["projects"], [])
        self.assertEqual(result["warnings"][0]["code"], "compose_root_unavailable")

    def test_depth_and_project_limits_are_bounded(self):
        self.make_project("one")
        nested = self.root / "category" / "two"
        nested.mkdir(parents=True)
        (nested / "compose.yml").write_text("services: {}\n", encoding="utf-8")
        result = self.service(max_depth=1, max_projects=1).discover(FakeEngine())
        self.assertLessEqual(len(result["projects"]), 1)
        self.assertLessEqual(result["scan"]["directories_scanned"], 3)

    def test_cache_avoids_repeated_filesystem_and_engine_scans(self):
        self.make_project("cached")
        service = self.service(cache_seconds=60)
        engine = FakeEngine()
        first = service.discover(engine)
        (self.root / "later").mkdir()
        (self.root / "later" / "compose.yaml").write_text("services: {}\n", encoding="utf-8")
        second = service.discover(engine)
        self.assertEqual(len(first["projects"]), len(second["projects"]))
        self.assertEqual(engine.calls, 1)
        third = service.discover(engine, force=True)
        self.assertEqual(len(third["projects"]), 2)
        self.assertEqual(engine.calls, 2)

    def test_container_inventory_truncation_is_reported(self):
        self.make_project("truncated")
        result = self.service().discover(FakeEngine(truncated=True))
        self.assertTrue(result["scan"]["container_inventory_truncated"])
        self.assertEqual(result["scan"]["container_inventory"], "truncated")
        self.assertEqual(result["projects"][0]["status"], "unknown")

    def test_working_directory_symlink_path_is_normalized_for_matching(self):
        directory = self.make_project("canonical-stack")
        alias = self.base / "canonical-stack-alias"
        try:
            alias.symlink_to(directory, target_is_directory=True)
        except OSError:
            self.skipTest("symlink creation is not available")
        engine = FakeEngine([container("different-compose-name", "web", "running", str(alias), "canonical-stack-web-1")])
        result = self.service().discover(engine)
        self.assertEqual(result["projects"][0]["project_name"], "different-compose-name")
        self.assertEqual(result["projects"][0]["services"], ["web"])

    def test_multiple_compose_files_are_one_project(self):
        directory = self.make_project("multi", "compose.yaml")
        (directory / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
        result = self.service().discover(FakeEngine())
        self.assertEqual(len(result["projects"]), 1)
        self.assertEqual(len(result["projects"][0]["compose_files"]), 2)


class ComposeApiContractTests(unittest.TestCase):
    def test_projects_route_is_registered_and_operator_protected(self):
        from app.api.compose import router

        route = next(item for item in router.routes if getattr(item, "path", "") == "/api/compose/projects")
        self.assertIn("GET", route.methods)
        self.assertTrue(route.dependant.dependencies)


if __name__ == "__main__":
    unittest.main()
