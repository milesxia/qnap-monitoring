from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.services.compose_discovery import ComposeProjectDiscovery
from app.services.compose_editor import ComposeEditorError, ComposeProjectEditor, validate_compose_yaml


class FakeEngine:
    def list_containers(self, limit=100):
        return {"items": [], "count": 0, "truncated": False}


class ComposeProjectEditorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name) / "share"
        self.root = self.base / "Container"
        self.project_dir = self.root / "demo"
        self.project_dir.mkdir(parents=True)
        self.compose_file = self.project_dir / "compose.yaml"
        self.original = "services:\n  web:\n    image: nginx:alpine\n"
        self.compose_file.write_text(self.original, encoding="utf-8")
        self.data_dir = Path(self.temp.name) / "data"
        self.discovery = ComposeProjectDiscovery(
            roots=[str(self.root)], share_base=self.base, cache_seconds=0,
        )
        self.project_id = self.discovery.discover(FakeEngine())["projects"][0]["project_id"]

    def tearDown(self):
        self.temp.cleanup()

    def editor(self, writable=True, **kwargs):
        roots = [str(self.root)] if writable else []
        # Never use the host's docker: its compose version would decide the result.
        kwargs.setdefault("compose_cli", "/definitely/missing/docker-compose")
        return ComposeProjectEditor(
            writable_roots=roots, share_base=self.base, data_dir=self.data_dir, **kwargs,
        )

    def test_validates_minimal_compose_structure(self):
        result = validate_compose_yaml("services:\n  api:\n    image: example/api\n")
        self.assertTrue(result["valid"])
        self.assertEqual(result["services"], ["api"])

    def test_treats_yaml_12_boolean_words_as_compose_strings(self):
        result = validate_compose_yaml("services:\n  on:\n    image: nginx\n")
        self.assertEqual(result["services"], ["on"])

    def test_supports_yaml_anchors_and_merge_keys(self):
        content = (
            "x-defaults: &defaults\n"
            "  restart: unless-stopped\n"
            "services:\n"
            "  web:\n"
            "    <<: *defaults\n"
            "    restart: always\n"
            "    image: nginx\n"
        )
        result = validate_compose_yaml(content)
        self.assertTrue(result["valid"])

    def test_rejects_excessive_yaml_nesting_and_aliases(self):
        deep = "services:\n  web:\n    image: nginx\n    x: " + ("[" * 70) + "0" + ("]" * 70) + "\n"
        with self.assertRaises(ComposeEditorError) as caught:
            validate_compose_yaml(deep)
        self.assertEqual(caught.exception.code, "yaml_too_complex")

        aliases = "x: &shared value\nservices:\n  web:\n    image: nginx\n    x:\n" + "      - *shared\n" * 257
        with self.assertRaises(ComposeEditorError) as caught:
            validate_compose_yaml(aliases)
        self.assertEqual(caught.exception.code, "yaml_too_complex")

    def test_rejects_invalid_yaml_without_echoing_content(self):
        secret = "PASSWORD=do-not-leak"
        with self.assertRaises(ComposeEditorError) as caught:
            validate_compose_yaml(f"services: [\n  {secret}\n")
        self.assertEqual(caught.exception.code, "invalid_yaml")
        self.assertNotIn(secret, caught.exception.message)

    def test_rejects_duplicate_yaml_keys(self):
        with self.assertRaises(ComposeEditorError) as caught:
            validate_compose_yaml("services:\n  web:\n    image: a\n  web:\n    image: b\n")
        self.assertEqual(caught.exception.code, "duplicate_yaml_key")

    def test_rejects_non_mapping_or_missing_services(self):
        for content in ("[]\n", "name: demo\n", "services: []\n"):
            with self.subTest(content=content):
                with self.assertRaises(ComposeEditorError):
                    validate_compose_yaml(content)

    def test_read_returns_hash_and_does_not_expose_env_file(self):
        (self.project_dir / ".env").write_text("TOKEN=secret-value\n", encoding="utf-8")
        result = self.editor().read_yaml(self.project_id, self.discovery, FakeEngine())
        self.assertEqual(result["content"], self.original)
        self.assertEqual(result["sha256"], hashlib.sha256(self.original.encode()).hexdigest())
        self.assertTrue(result["writable"])
        self.assertFalse(result["env_file_content_exposed"])
        self.assertNotIn("secret-value", repr(result))

    def test_save_is_disabled_without_explicit_writable_root(self):
        with self.assertRaises(ComposeEditorError) as caught:
            self.editor(writable=False).save_yaml(
                self.project_id, self.discovery, FakeEngine(), "compose.yaml",
                "services:\n  web:\n    image: nginx:latest\n",
                hashlib.sha256(self.original.encode()).hexdigest(),
            )
        self.assertEqual(caught.exception.code, "compose_root_read_only")
        self.assertEqual(self.compose_file.read_text(), self.original)

    def test_save_rejects_read_only_mount_even_when_root_is_allowlisted(self):
        editor = self.editor()
        readonly = type("StatVFS", (), {"f_flag": getattr(os, "ST_RDONLY", 1)})()
        with patch("app.services.compose_editor.os.statvfs", return_value=readonly):
            with self.assertRaises(ComposeEditorError) as caught:
                editor.save_yaml(
                    self.project_id, self.discovery, FakeEngine(), "compose.yaml",
                    "services:\n  web:\n    image: nginx:latest\n",
                    hashlib.sha256(self.original.encode()).hexdigest(),
                )
        self.assertEqual(caught.exception.code, "compose_mount_read_only")
        self.assertEqual(self.compose_file.read_text(), self.original)

    def test_save_creates_private_backup_and_updates_file_atomically(self):
        new_content = "services:\n  web:\n    image: nginx:latest\n"
        result = self.editor().save_yaml(
            self.project_id, self.discovery, FakeEngine(), "compose.yaml",
            new_content, hashlib.sha256(self.original.encode()).hexdigest(),
        )
        self.assertTrue(result["saved"])
        self.assertEqual(self.compose_file.read_text(), new_content)
        backup = self.data_dir / "compose-backups" / self.project_id / result["backup_id"]
        self.assertEqual(backup.read_text(), self.original)
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)

    def test_optimistic_lock_rejects_external_change(self):
        self.compose_file.write_text("services:\n  web:\n    image: changed\n", encoding="utf-8")
        with self.assertRaises(ComposeEditorError) as caught:
            self.editor().save_yaml(
                self.project_id, self.discovery, FakeEngine(), "compose.yaml",
                "services:\n  web:\n    image: nginx:latest\n",
                hashlib.sha256(self.original.encode()).hexdigest(),
            )
        self.assertEqual(caught.exception.code, "compose_file_conflict")

    def test_invalid_content_never_changes_original_file(self):
        with self.assertRaises(ComposeEditorError):
            self.editor().save_yaml(
                self.project_id, self.discovery, FakeEngine(), "compose.yaml",
                "services: []\n", hashlib.sha256(self.original.encode()).hexdigest(),
            )
        self.assertEqual(self.compose_file.read_text(), self.original)

    def test_multiple_compose_files_require_explicit_selection(self):
        (self.project_dir / "docker-compose.yml").write_text(self.original, encoding="utf-8")
        discovery = ComposeProjectDiscovery(roots=[str(self.root)], share_base=self.base, cache_seconds=0)
        project_id = discovery.discover(FakeEngine())["projects"][0]["project_id"]
        with self.assertRaises(ComposeEditorError) as caught:
            self.editor().read_yaml(project_id, discovery, FakeEngine())
        self.assertEqual(caught.exception.code, "compose_file_selection_required")

    def test_rejects_unsupported_filename_and_path_traversal(self):
        for filename in ("../compose.yaml", "/etc/passwd", "compose.override.yaml"):
            with self.subTest(filename=filename):
                with self.assertRaises(ComposeEditorError):
                    self.editor().read_yaml(self.project_id, self.discovery, FakeEngine(), filename)

    def test_rejects_symlink_compose_file(self):
        target = Path(self.temp.name) / "outside.yaml"
        target.write_text(self.original, encoding="utf-8")
        self.compose_file.unlink()
        try:
            self.compose_file.symlink_to(target)
        except OSError:
            self.skipTest("symlink creation unavailable")
        with self.assertRaises(ComposeEditorError):
            self.editor().read_yaml(self.project_id, self.discovery, FakeEngine(), "compose.yaml")

    def test_compose_cli_unavailable_is_reported_as_partial_validation(self):
        editor = self.editor(compose_cli="/definitely/missing/docker-compose")
        result = editor.validate_yaml(
            self.project_id, self.discovery, FakeEngine(), "compose.yaml",
            "services:\n  web:\n    image: nginx:alpine\n",
        )
        self.assertTrue(result["valid"])
        self.assertFalse(result["fully_validated"])
        self.assertEqual(result["compose_cli"]["status"], "unavailable")

    def test_compose_cli_failure_blocks_save(self):
        editor = self.editor(compose_cli="/definitely/missing/docker-compose")
        with patch.object(editor, "_run_compose_cli", return_value={"status": "failed", "message": "failed"}):
            with self.assertRaises(ComposeEditorError) as caught:
                editor.save_yaml(
                    self.project_id, self.discovery, FakeEngine(), "compose.yaml",
                    "services:\n  web:\n    image: nginx:latest\n",
                    hashlib.sha256(self.original.encode()).hexdigest(),
                )
        self.assertEqual(caught.exception.code, "compose_config_invalid")
        self.assertEqual(self.compose_file.read_text(), self.original)

    def test_compose_cli_success_reports_full_validation(self):
        editor = self.editor(compose_cli="/bin/true")
        with patch.object(editor, "_run_compose_cli", return_value={"status": "passed", "message": "ok"}):
            result = editor.validate_yaml(
                self.project_id, self.discovery, FakeEngine(), "compose.yaml",
                "services:\n  web:\n    image: nginx:alpine\n",
            )
        self.assertTrue(result["fully_validated"])


class ComposeEditorApiContractTests(unittest.TestCase):
    def test_editor_router_registers_get_validate_and_put_routes(self):
        from app.api.compose_editor import router
        methods_by_path = {}
        for item in router.routes:
            methods_by_path.setdefault(item.path, set()).update(item.methods or set())
        self.assertIn("/projects/{project_id}/yaml", methods_by_path)
        self.assertIn("GET", methods_by_path["/projects/{project_id}/yaml"])
        self.assertIn("PUT", methods_by_path["/projects/{project_id}/yaml"])
        self.assertIn("/projects/{project_id}/validate", methods_by_path)
        self.assertIn("POST", methods_by_path["/projects/{project_id}/validate"])

    def test_compose_discovery_router_can_mount_editor_routes(self):
        from app.api.compose import router as compose_router
        from app.api.compose_editor import router as editor_router
        compose_router.include_router(editor_router)
        paths = {item.path for item in compose_router.routes}
        self.assertIn("/api/compose/projects/{project_id}/yaml", paths)
        self.assertIn("/api/compose/projects/{project_id}/validate", paths)


if __name__ == "__main__":
    unittest.main()
