"""Online encrypted backups: download behind step-up, and a real offline restore of the result."""
from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import auth as auth_api
from app.api import security_center as security_api
from app.auth.login_guard import LoginGuard
from app.services.security_center.backup import BackupError, inspect_native, restore_native
from app.services.security_center.runtime import SecurityCenter
from app.storage.app_db import AppDB

ADMIN_PW = "admin-pass-1234"
ARCHIVE_PW = "archive-password-123"


class OnlineBackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)
        self.db = AppDB(self.data / "app.db", "lite", "admin", "initial-pass-123")
        self.db.set_password(1, ADMIN_PW, must_change=False)
        self.db.create_user("before-backup", "user-pass-12345", "viewer")
        app = FastAPI()
        app.state.app_db = self.db
        app.state.login_guard = LoginGuard()
        app.state.security_center = SecurityCenter(self.data, self.data / "app.db")
        app.include_router(auth_api.router)
        app.include_router(security_api.router)
        self.client = TestClient(app)
        self.assertEqual(self.client.post("/api/auth/login", json={"username": "admin", "password": ADMIN_PW}).status_code, 200)

    def tearDown(self):
        self.client.close()
        self.tmp.cleanup()

    def download(self, password=ARCHIVE_PW):
        return self.client.post("/api/security/backups/download", json={"password": password})

    def test_download_requires_a_recent_password_check(self):
        response = self.download()
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"]["code"], "step_up_required")

    def test_short_archive_passwords_are_refused(self):
        self.client.post("/api/auth/step-up", json={"password": ADMIN_PW})
        self.assertEqual(self.download("too-short").status_code, 422)

    def test_downloaded_archive_restores_offline(self):
        self.client.post("/api/auth/step-up", json={"password": ADMIN_PW})
        response = self.download()
        self.assertEqual(response.status_code, 200)
        archive = response.content
        digest = response.headers["X-Archive-SHA256"]
        self.assertEqual(hashlib.sha256(archive).hexdigest(), digest)
        self.assertIn(".qnbk", response.headers["Content-Disposition"])
        self.assertNotIn(b"before-backup", archive)  # encrypted, not a plain zip

        path = self.data / "backup.qnbk"
        path.write_bytes(archive)
        summary = inspect_native(path, ARCHIVE_PW)
        self.assertIn("app.db", {item["relative_path"] for item in summary["files"]})
        with self.assertRaises(BackupError):
            inspect_native(path, "a-wrong-password-1")

        self.db.create_user("after-backup", "user-pass-12345", "viewer")
        self.client.close()  # release the test client before an offline restore
        restore_native(self.data, path, ARCHIVE_PW, digest, confirm_restore=True)
        restored = {user["username"] for user in AppDB(self.data / "app.db", "lite", "admin", "unused-pass-123").list_users()}
        self.assertIn("before-backup", restored)
        self.assertNotIn("after-backup", restored)


    def test_account_events_list_sign_ins_and_failures(self):
        self.client.post("/api/auth/login", json={"username": "admin", "password": "wrong-password"})
        events = self.client.get("/api/security/account-events").json()["events"]
        actions = [item["action"] for item in events]
        self.assertIn("login", actions)
        self.assertIn("login_failed", actions)
        failed = next(item for item in events if item["action"] == "login_failed")
        self.assertEqual(failed["detail"]["username"], "admin")
        only_failures = self.client.get("/api/security/account-events?failures=true").json()["events"]
        self.assertTrue(only_failures and all(item["action"].endswith(("_failed", "_rejected")) for item in only_failures))


if __name__ == "__main__":
    unittest.main()
