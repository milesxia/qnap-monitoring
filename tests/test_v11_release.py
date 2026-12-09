"""Release 11.0.0-alpha.1: one version everywhere and a random first password."""
from __future__ import annotations

import stat
import tempfile
import unittest
from pathlib import Path

from app.main import first_start_banner
from app.storage.app_db import AppDB

ROOT = Path(__file__).resolve().parents[1]
VERSION = "11.0.0-alpha.1"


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
