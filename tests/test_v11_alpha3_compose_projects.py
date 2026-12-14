"""New Compose projects, .env editing and taking over plain containers."""
from __future__ import annotations

import asyncio
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.services.compose_discovery import ComposeProjectDiscovery
from app.services.compose_editor import ComposeEditorError, ComposeProjectEditor
from app.services.compose_operations import ComposeOperationError, ComposeProjectOperations
from app.services.compose_projects import ComposeProjectManager

CID = "1" * 64
YAML = "services:\n  web:\n    image: nginx:alpine\n"


class FakeOperations:
    def __init__(self, fail_up=False):
        self.fail_up = fail_up
        self.commands = []

    def _require_engine(self, mutations=True):
        return None

    def _cli_command(self):
        return ["docker", "compose"]

    def _run_cli(self, args, directory, timeout=30, capture=True):
        self.commands.append(args)
        code = 1 if (self.fail_up and "up" in args) else 0
        return subprocess.CompletedProcess(args, code, "", "")


class FakeEngine:
    enabled = True
    mutations_enabled = True

    def __init__(self):
        self.calls = []

    @staticmethod
    def validate_container_id(value):
        return value

    def inspect_container_raw(self, value):
        return {"Id": CID, "Name": "/whoami", "State": {"Running": True},
                "Config": {"Image": "traefik/whoami", "Env": [], "Labels": {}},
                "HostConfig": {"NetworkMode": "bridge", "PortBindings": {"80/tcp": [{"HostPort": "8081"}]},
                               "RestartPolicy": {"Name": "always"}},
                "Mounts": []}

    def inspect_image_raw(self, value):
        return {"Config": {"Env": [], "Labels": {}}}

    def list_containers(self, limit=100):
        return {"items": [], "truncated": False}

    def stop_container(self, value):
        self.calls.append(("stop", value))

    def start_container(self, value):
        self.calls.append(("start", value))

    def rename_container(self, value, name):
        self.calls.append(("rename", value, name))

    def remove_container(self, value, force=False):
        self.calls.append(("remove", value))


async def no_progress(_):
    return None


class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.share = Path(self.temp.name, "share")
        self.root = self.share / "Container"
        self.root.mkdir(parents=True)
        self.engine = FakeEngine()
        self.discovery = ComposeProjectDiscovery(roots=[str(self.root)], share_base=self.share, cache_seconds=0)
        self.editor = ComposeProjectEditor(writable_roots=[str(self.root)], share_base=self.share,
                                           data_dir=Path(self.temp.name, "data"), compose_cli="/definitely/missing/docker")
        self.manager = ComposeProjectManager(self.engine, self.discovery, self.editor, FakeOperations())

    def tearDown(self):
        self.temp.cleanup()

    def test_create_project_writes_files_privately(self):
        result = self.manager.create_project("web", YAML, env="PASSWORD=x\n")
        folder = self.root / "web"
        self.assertEqual((folder / "docker-compose.yml").read_text(), YAML)
        self.assertEqual(oct((folder / ".env").stat().st_mode & 0o777), "0o600")
        self.assertEqual(result["services"], ["web"])
        projects = self.discovery.discover(engine=self.engine, force=True)["projects"]
        self.assertEqual([item["project_id"] for item in projects], [result["project_id"]])

    def test_create_refuses_bad_names_existing_folders_and_empty_files(self):
        for name in ("Web", "../x", "a b", ""):
            with self.assertRaises(ComposeEditorError):
                self.manager.create_project(name, YAML)
        (self.root / "taken").mkdir()
        with self.assertRaises(ComposeEditorError):
            self.manager.create_project("taken", YAML)
        with self.assertRaises(ComposeEditorError):
            self.manager.create_project("empty", "services: {}\n")
        self.assertFalse((self.root / "empty").exists())

    def test_env_round_trip_with_conflict_check_and_backup(self):
        project_id = self.manager.create_project("web", YAML, env="A=1\n")["project_id"]
        first = self.manager.read_env(project_id)
        self.assertEqual(first["content"], "A=1\n")
        saved = self.manager.save_env(project_id, "A=2\n", first["sha256"])
        self.assertTrue(saved["saved"])
        with self.assertRaises(ComposeEditorError):
            self.manager.save_env(project_id, "A=3\n", first["sha256"])
        backups = list(Path(self.temp.name, "data", "compose-backups", project_id).iterdir())
        self.assertEqual(len(backups), 1)

    def test_takeover_parks_old_container_and_removes_it_after_success(self):
        self.manager.register(type("T", (), {"register_handler": lambda s, n, h: setattr(self, "handler", h)})())
        result = asyncio.run(self.handler({"container_id": CID, "confirm": True}, no_progress))
        self.assertTrue(result["taken_over"])
        self.assertTrue((self.root / "whoami" / "docker-compose.yml").exists())
        kinds = [call[0] for call in self.engine.calls]
        self.assertEqual(kinds, ["stop", "rename", "remove"])
        self.assertTrue(self.engine.calls[1][2].startswith("whoami-qm-takeover-"))

    def test_failed_takeover_restores_the_original_container(self):
        self.manager.operations = FakeOperations(fail_up=True)
        self.manager.register(type("T", (), {"register_handler": lambda s, n, h: setattr(self, "handler", h)})())
        with self.assertRaises(ComposeOperationError) as raised:
            asyncio.run(self.handler({"container_id": CID, "confirm": True}, no_progress))
        self.assertEqual(raised.exception.code, "takeover_failed")
        self.assertEqual([call[0] for call in self.engine.calls], ["stop", "rename", "rename", "start"])
        self.assertEqual(self.engine.calls[2], ("rename", CID, "whoami"))

    def test_takeover_needs_confirmation(self):
        self.manager.register(type("T", (), {"register_handler": lambda s, n, h: setattr(self, "handler", h)})())
        with self.assertRaises(ComposeOperationError):
            asyncio.run(self.handler({"container_id": CID}, no_progress))


class ComposeFilesTests(unittest.TestCase):
    def test_container_station_resource_file_and_project_name_are_kept(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "docker-compose.yml").write_text(YAML)
            Path(folder, "docker-compose.resource.yml").write_text("services: {}\n")
            project = {"project_name": "jellyfin", "directory": folder, "containers": [
                {"config_files": f"{folder}/docker-compose.yml,{folder}/docker-compose.resource.yml,/elsewhere/x.yml"}]}
            files = ComposeProjectOperations.compose_files(project, "docker-compose.yml")
            self.assertEqual(files, ["docker-compose.yml", "docker-compose.resource.yml"])
            operations = ComposeProjectOperations.__new__(ComposeProjectOperations)
            operations._cli_command = lambda: ["docker", "compose"]
            base = operations._compose_base(Path(folder), "docker-compose.yml", project)
            self.assertEqual(base, ["docker", "compose", "-p", "jellyfin", "-f", "docker-compose.yml",
                                    "-f", "docker-compose.resource.yml", "--project-directory", folder])

    @patch.dict(os.environ, {}, clear=False)
    def test_compose_actions_are_on_by_default(self):
        os.environ.pop("QNAP_COMPOSE_OPERATIONS_ENABLED", None)
        operations = ComposeProjectOperations.__new__(ComposeProjectOperations)
        operations.engine = type("E", (), {"enabled": True, "mutations_enabled": True})()
        operations._require_engine(mutations=True)
        os.environ["QNAP_COMPOSE_OPERATIONS_ENABLED"] = "false"
        with self.assertRaises(ComposeOperationError):
            operations._require_engine(mutations=True)


class UnmountedProjectTests(unittest.TestCase):
    def test_projects_docker_knows_but_the_panel_cannot_read_are_listed_with_the_line_to_add(self):
        with tempfile.TemporaryDirectory() as folder:
            share = Path(folder, "share")
            (share / "Container").mkdir(parents=True)
            app_dir = "/share/CACHEDEV1_DATA/.qpkg/container-station/data/application/jellyfin"
            engine = type("E", (), {"list_containers": lambda self, limit=100: {"truncated": False, "items": [{
                "id": "9" * 64, "names": ["jellyfin"], "image": "jellyfin/jellyfin", "state": "running",
                "labels": {"com.docker.compose.project": "jellyfin", "com.docker.compose.service": "jellyfin",
                           "com.docker.compose.project.working_dir": app_dir,
                           "com.docker.compose.project.config_files": f"{app_dir}/docker-compose.yml,{app_dir}/docker-compose.resource.yml"}}]}})()
            result = ComposeProjectDiscovery(roots=[str(share / "Container")], share_base=share, cache_seconds=0).discover(engine=engine)
            [project] = result["projects"]
            self.assertFalse(project["files_reachable"])
            self.assertEqual(project["status"], "running")
            self.assertEqual(project["recorded_files"], ["docker-compose.yml", "docker-compose.resource.yml"])
            self.assertEqual(project["mount_hint"], "- /share/CACHEDEV1_DATA/.qpkg/container-station/data/application:/share/CACHEDEV1_DATA/.qpkg/container-station/data/application")


if __name__ == "__main__":
    unittest.main()


class StagedTakeoverTests(ProjectTests):
    def test_edited_file_is_staged_privately_and_used_once(self):
        edited = "services:\n  whoami:\n    image: traefik/whoami\n    container_name: whoami\n    network_mode: bridge\n    ports: ['8082:80']\n"
        self.manager.stage_takeover_yaml(CID, edited)
        staged = Path(self.temp.name, "data", "compose-takeover", f"{CID}.yml")
        self.assertEqual(oct(staged.stat().st_mode & 0o777), "0o600")
        self.manager.register(type("T", (), {"register_handler": lambda s, n, h: setattr(self, "handler", h)})())
        asyncio.run(self.handler({"container_id": CID, "confirm": True, "staged": True}, no_progress))
        self.assertIn("8082:80", (self.root / "whoami" / "docker-compose.yml").read_text())
        self.assertFalse(staged.exists())
