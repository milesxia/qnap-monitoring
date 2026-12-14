"""Release 11.0.0-alpha.2: one version everywhere and a random first password."""
from __future__ import annotations

import stat
import tempfile
import unittest
from pathlib import Path

from app.main import first_start_banner
from app.storage.app_db import AppDB

ROOT = Path(__file__).resolve().parents[1]
VERSION = "11.0.0-alpha.2"


class ReleaseTests(unittest.TestCase):
    def test_one_version_everywhere(self):
        for rel in ("app/config.py", "Dockerfile", "docker-compose.yml", "frontend/package.json", "frontend/package-lock.json", "README.md"):
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn(VERSION, text, rel)
            self.assertNotIn("10.0.0-alpha.2", text.split("## 10.0.0")[0] if rel == "README.md" else text, rel)

    def test_first_start_without_a_password_generates_one(self):
        with tempfile.TemporaryDirectory() as folder:
            db = AppDB(Path(folder) / "app.db", "lite", "qnap", "")
            password = db.generated_password
            self.assertTrue(password and len(password) >= 16)
            user = db.authenticate("qnap", password)
            self.assertTrue(user and user["must_change_password"])
            note = db.initial_password_note
            self.assertIn(password, note.read_text(encoding="utf-8"))
            self.assertEqual(stat.S_IMODE(note.stat().st_mode), 0o600)
            self.assertIn(password, first_start_banner("qnap", password))
            self.assertIsNone(AppDB(Path(folder) / "app.db", "lite", "qnap", "").generated_password, "only on the very first start")
            db.clear_initial_password_note()
            self.assertFalse(note.exists())

    def test_an_explicit_password_is_used_and_nothing_is_written(self):
        with tempfile.TemporaryDirectory() as folder:
            db = AppDB(Path(folder) / "app.db", "lite", "qnap", "chosen-pass-1234")
            self.assertIsNone(db.generated_password)
            self.assertTrue(db.authenticate("qnap", "chosen-pass-1234"))
            self.assertFalse(db.initial_password_note.exists())


if __name__ == "__main__":
    unittest.main()


class DocumentationTests(unittest.TestCase):
    def test_readmes_licence_and_changelog(self):
        english = (ROOT / "README.md").read_text(encoding="utf-8")
        chinese = (ROOT / "README.zh-CN.md").read_text(encoding="utf-8")
        self.assertIn("not affiliated with or endorsed by QNAP", english)
        self.assertIn("没有隶属或背书关系", chinese)
        self.assertIn("README.zh-CN.md", english)
        self.assertIn("(README.md)", chinese)
        for text in (english, chinese):
            self.assertIn("docker.sock", text)
            self.assertIn("initial-admin-password.txt", text)
            self.assertIn("QNAP_UPDATE_CHECK", text)
            self.assertIn("[MIT](LICENSE)", text)
        self.assertTrue((ROOT / "LICENSE").read_text(encoding="utf-8").startswith("MIT License"))
        self.assertIn(f"## {VERSION}", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))
        self.assertIn('org.opencontainers.image.licenses="MIT"', (ROOT / "Dockerfile").read_text(encoding="utf-8"))

    def test_documented_settings_exist_in_the_code(self):
        import re
        code = "\n".join(path.read_text(encoding="utf-8") for path in (ROOT / "app").rglob("*.py"))
        for name in set(re.findall(r"`(QNAP_[A-Z_]+|NAS_IP|SNMP_COMMUNITY)`", (ROOT / "README.md").read_text(encoding="utf-8"))):
            self.assertIn(name, code, f"README documents {name}, which the app does not read")


class ReleasePackageTests(unittest.TestCase):
    def setUp(self):
        self.script = (ROOT / "scripts/package/apply.sh").read_text(encoding="utf-8")

    def test_publishes_this_version_to_the_public_repository(self):
        self.assertIn(f'VERSION="{VERSION}"', self.script)
        self.assertIn('REPOSITORY="milesxia/qnap-monitoring"', self.script)
        self.assertIn('PLATFORMS="linux/amd64,linux/arm64"', self.script)
        self.assertIn('-t "$REPOSITORY:$VERSION" -t "$REPOSITORY:latest"', self.script)

    def test_checks_come_before_the_push_and_credentials_are_never_handled(self):
        push = self.script.index("--push")
        for check in ("pytest -q", "npm test", "npm run build", "validate_project.py", "/api/health"):
            self.assertLess(self.script.index(check), push, check)
        self.assertLess(self.script.index("docker_logged_in"), self.script.index("git fetch"))
        self.assertNotIn("--password", self.script)

    def test_github_comes_after_docker_hub_and_never_forces(self):
        verified = self.script.index("imagetools inspect")
        for push in [i for i in range(len(self.script)) if self.script.startswith("git push", i)]:
            self.assertGreater(push, verified)
        self.assertNotIn("--force", self.script)
        self.assertNotIn("+refs", self.script.split("git push", 1)[1])
        self.assertIn('git merge-base --is-ancestor "$REMOTE_MAIN" "$NEW"', self.script)


class DockerHubOverviewTests(unittest.TestCase):
    """DOCKERHUB.md is pasted into the Docker Hub overview at each release."""

    def setUp(self):
        import yaml
        self.text = (ROOT / "DOCKERHUB.md").read_text(encoding="utf-8")
        block = self.text.split("```yaml\n", 1)[1].split("```", 1)[0]
        self.snippet = yaml.safe_load(block)["services"]["qnap-monitoring"]
        self.compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))["services"]["qnap-monitoring"]

    def test_fits_docker_hub_and_names_this_version(self):
        self.assertLess(len(self.text.encode("utf-8")), 25000)
        self.assertIn(f"`{VERSION}`", self.text)
        self.assertIn("not affiliated", self.text)

    def test_compose_snippet_matches_the_deployment_file(self):
        for key in ("image", "privileged", "ports", "volumes", "logging"):
            self.assertEqual(self.snippet[key], self.compose[key], key)
        for name, value in self.snippet["environment"].items():
            self.assertEqual(self.compose["environment"].get(name), value, name)
        self.assertNotIn("QNAP_ADMIN_PASSWORD", self.snippet["environment"])


class NoLogoutAdviceTests(unittest.TestCase):
    def test_release_script_never_tells_the_user_to_log_out(self):
        # The user publishes repeatedly from the same Codespace; logging out only gets in the way.
        self.assertNotIn("docker logout", (ROOT / "scripts/package/apply.sh").read_text(encoding="utf-8"))
