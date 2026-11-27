from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from app.services.automation_update_store import AutomationUpdateStore, AutomationUpdateStoreError


class AutomationUpdateStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "app.db"
        self.store = AutomationUpdateStore(self.db, key_path=Path(self.tmp.name) / "navigation.key")

    def tearDown(self):
        self.tmp.cleanup()

    def test_auto_update_is_opt_in_by_default(self):
        policy = self.store.upsert_policy("a" * 64, {})
        self.assertFalse(policy["auto_update_enabled"])
        self.assertFalse(policy["recovery_enabled"])

    def test_snapshot_is_encrypted_at_rest_and_decrypts(self):
        secret = "DB_PASSWORD=do-not-store-plain"
        plan = self.store.save_plan(
            container_id="a" * 64,
            image_reference="example/app:latest",
            old_image_id="sha256:" + "1" * 64,
            target_image_id="sha256:" + "2" * 64,
            original_name="app",
            backup_name="qnap-update-backup-a",
            snapshot={"config": {"Env": [secret]}, "host_config": {"Mounts": []}},
            old_running=True,
        )
        conn = sqlite3.connect(self.db)
        try:
            raw = conn.execute("SELECT snapshot_enc FROM automation_update_plans WHERE plan_id=?", (plan["plan_id"],)).fetchone()[0]
        finally:
            conn.close()
        self.assertNotIn(secret, raw)
        loaded = self.store.get_plan(plan["plan_id"], decrypt=True)
        self.assertEqual(loaded["snapshot"]["config"]["Env"], [secret])

    def test_plan_state_and_backup_retention_are_persisted(self):
        plan = self.store.save_plan(
            container_id="b" * 64,
            image_reference="example/app:stable",
            old_image_id="sha256:" + "3" * 64,
            target_image_id="sha256:" + "4" * 64,
            original_name="app",
            backup_name="qnap-update-backup-b",
            snapshot={"config": {}, "host_config": {}},
            old_running=True,
        )
        self.assertTrue(self.store.mark_plan_queued(plan["plan_id"]))
        self.store.update_plan(plan["plan_id"], state="completed", cleanup_after=123456)
        cleanup = self.store.list_cleanup_plans(now=123456)
        self.assertEqual(len(cleanup), 1)
        self.assertEqual(cleanup[0]["plan_id"], plan["plan_id"])

    def test_update_run_redacts_and_bounds_detail(self):
        plan = self.store.save_plan(
            container_id="c" * 64,
            image_reference="example/app:latest",
            old_image_id="sha256:" + "5" * 64,
            target_image_id="sha256:" + "6" * 64,
            original_name="app",
            backup_name="qnap-update-backup-c",
            snapshot={"config": {}, "host_config": {}},
            old_running=True,
        )
        run_id = self.store.create_run(plan)
        self.store.finish_run(run_id, "succeeded", detail={"volumes_removed": False})
        rows = self.store.list_runs()
        self.assertEqual(rows[0]["status"], "succeeded")
        self.assertFalse(rows[0]["detail"]["volumes_removed"])

    def test_snapshot_size_is_bounded(self):
        with self.assertRaises(AutomationUpdateStoreError) as ctx:
            self.store.save_plan(
                container_id="d" * 64,
                image_reference="example/app:latest",
                old_image_id="sha256:" + "7" * 64,
                target_image_id="sha256:" + "8" * 64,
                original_name="app",
                backup_name="qnap-update-backup-d",
                snapshot={"config": {"large": "x" * (1024 * 1024 + 1)}, "host_config": {}},
                old_running=True,
            )
        self.assertEqual(ctx.exception.code, "snapshot_too_large")


if __name__ == "__main__":
    unittest.main()
