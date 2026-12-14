import os
import tempfile
import unittest
from pathlib import Path

from app.services.security_center import online_restore
from app.services.security_center.backup import BackupError, backup_online
from app.storage.app_db import AppDB

PASSWORD = "backup-pass-12345"


class OnlineRestoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)
        self.db = AppDB(self.data / "app.db", "lite", "admin", "initial-pass-123")
        self.db.set_setting("device_name", "before")

    def tearDown(self):
        self.tmp.cleanup()

    def test_restore_runs_at_next_start_and_cleans_up(self):
        archive, summary = backup_online(self.data, PASSWORD)
        self.db.set_setting("device_name", "after")

        stored = online_restore.store(self.data, archive)
        self.assertEqual(stored["sha256"], summary["sha256"])
        with self.assertRaises(BackupError):
            online_restore.check(self.data, "wrong-password-123")
        checked = online_restore.check(self.data, PASSWORD)
        self.assertIn("app.db", checked["files"])
        with self.assertRaises(BackupError):
            online_restore.schedule(self.data, PASSWORD, "0" * 64)
        online_restore.schedule(self.data, PASSWORD, checked["sha256"])
        request = self.data / online_restore.FOLDER / online_restore.REQUEST
        self.assertEqual(request.stat().st_mode & 0o777, 0o600)
        self.assertTrue(online_restore.pending(self.data))

        outcome = online_restore.run_pending(self.data)
        self.assertEqual(outcome["status"], "restored", outcome)
        self.assertFalse(request.exists(), "the password file is removed")
        self.assertFalse((self.data / online_restore.FOLDER / online_restore.ARCHIVE).exists())
        self.assertEqual(AppDB(self.data / "app.db", "lite", "admin", "initial-pass-123").get_setting("device_name"), "before")
        self.assertEqual(online_restore.last_result(self.data)["status"], "restored")
        self.assertIsNone(online_restore.run_pending(self.data))

    def test_failed_restore_still_removes_the_password(self):
        archive, summary = backup_online(self.data, PASSWORD)
        online_restore.store(self.data, archive)
        online_restore.schedule(self.data, PASSWORD, summary["sha256"])
        (self.data / online_restore.FOLDER / online_restore.ARCHIVE).write_bytes(b"tampered")
        outcome = online_restore.run_pending(self.data)
        self.assertEqual(outcome["status"], "failed")
        self.assertFalse(online_restore.pending(self.data))


if __name__ == "__main__":
    unittest.main()
