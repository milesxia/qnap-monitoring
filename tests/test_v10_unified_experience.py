from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app.storage.app_db import AppDB

ROOT = Path(__file__).resolve().parents[1]


class V10UnifiedExperienceTests(unittest.TestCase):
    def test_version_starts_v10(self):
        for rel in ["Dockerfile", "docker-compose.yml", ".github/workflows/build-and-push.yml", "frontend/package.json", "frontend/package-lock.json", "app/config.py"]:
            self.assertIn("11.0.0-alpha.11", (ROOT / rel).read_text(encoding="utf-8"))

    def test_preferences_are_isolated_per_user(self):
        with TemporaryDirectory() as tmp:
            db = AppDB(Path(tmp) / "app.db", "admin", "qnap1234")
            admin = db.authenticate("admin", "qnap1234")
            other = db.create_user("viewer2", "1234567890", "viewer")
            db.set_user_preferences(admin["id"], {"skin": "tech", "density": "standard"})
            db.set_user_preferences(other["id"], {"skin": "light", "density": "spacious"})
            self.assertEqual(db.get_user_preferences(admin["id"])["preferences"]["skin"], "tech")
            self.assertEqual(db.get_user_preferences(other["id"])["preferences"]["skin"], "light")


if __name__ == "__main__":
    unittest.main()
