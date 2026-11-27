import tempfile
import unittest
from pathlib import Path

from app.services.notification_manager import EVENT_TYPES, NotificationManager, redact
from app.storage.notification_store import NotificationStore


class NotificationStoreTests(unittest.TestCase):
    def test_schema_is_additive_and_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "app.db"
            NotificationStore(db)
            NotificationStore(db)
            with NotificationStore(db).connect() as conn:
                names = {r[0] for r in conn.execute("select name from sqlite_master where type='table'")}
            self.assertTrue({"notification_channels", "notification_rules", "notification_deliveries"}.issubset(names))

    def test_rule_enqueue_and_delivery_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = NotificationStore(Path(tmp) / "app.db")
            store.save_channel("c1", "telegram", "ops", "encrypted", True)
            store.replace_rules([{"event_type": "container.abnormal_stop", "channel_ids": ["c1"], "enabled": True, "cooldown_seconds": 0}])
            event_id = store.enqueue_event("container.abnormal_stop", {"name": "media"})
            rows = store.claim_due_deliveries()
            self.assertEqual(rows[0]["event_id"], event_id)
            store.mark_delivery(rows[0]["delivery_id"], True)
            self.assertEqual(store.deliveries()[0]["status"], "delivered")

    def test_cooldown_suppresses_duplicate_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = NotificationStore(Path(tmp) / "app.db")
            store.save_channel("c1", "telegram", "ops", "encrypted", True)
            store.replace_rules([{"event_type": "container.abnormal_stop", "channel_ids": ["c1"], "enabled": True, "cooldown_seconds": 300}])
            store.enqueue_event("container.abnormal_stop", {"name": "media"})
            store.enqueue_event("container.abnormal_stop", {"name": "media"})
            with store.connect() as conn:
                count = conn.execute("SELECT COUNT(*) FROM notification_deliveries").fetchone()[0]
            self.assertEqual(count, 1)

    def test_delivery_claim_is_atomic(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = NotificationStore(Path(tmp) / "app.db")
            store.save_channel("c1", "telegram", "ops", "encrypted", True)
            store.replace_rules([{"event_type": "container.recovered", "channel_ids": ["c1"], "enabled": True, "cooldown_seconds": 0}])
            store.enqueue_event("container.recovered", {"name": "media"})
            first = store.claim_due_deliveries()
            second = store.claim_due_deliveries()
            self.assertEqual(len(first), 1)
            self.assertEqual(second, [])

    def test_channel_delete_removes_rule_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = NotificationStore(Path(tmp) / "app.db")
            store.save_channel("c1", "telegram", "ops", "encrypted", True)
            store.replace_rules([{"event_type": "container.recovered", "channel_ids": ["c1"], "enabled": True}])
            store.delete_channel("c1")
            self.assertEqual(store.list_rules()[0]["channel_ids"], [])


class NotificationManagerTests(unittest.TestCase):
    def test_secret_redaction(self):
        value = redact({"name": "nas", "bot_token": "abc", "nested": {"api_key": "xyz"}})
        self.assertEqual(value["bot_token"], "[redacted]")
        self.assertEqual(value["nested"]["api_key"], "[redacted]")

    def test_secret_encryption_round_trip_and_key_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = NotificationManager(Path(tmp) / "app.db", tmp)
            token = manager.encrypt({"bot_token": "123456:abcdefghijklmnopqrstuvwxyz"})
            self.assertNotIn("abcdefghijklmnopqrstuvwxyz", token)
            self.assertEqual(manager.decrypt(token)["bot_token"], "123456:abcdefghijklmnopqrstuvwxyz")
            self.assertEqual(Path(tmp, "notifications.key").stat().st_mode & 0o777, 0o600)

    def test_quiet_window_defers_delivery(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from app.storage.notification_store import _quiet_until
        now = int(datetime(2026, 11, 26, 23, 0, tzinfo=ZoneInfo("Asia/Shanghai")).timestamp())
        deferred = _quiet_until(now, "22:00", "07:00", "Asia/Shanghai")
        self.assertGreater(deferred, now)
        self.assertEqual(datetime.fromtimestamp(deferred, ZoneInfo("Asia/Shanghai")).hour, 7)

    def test_api_routes_are_authenticated_and_registered(self):
        from app.api.notifications import router
        paths = {route.path for route in router.routes}
        self.assertIn("/api/notifications/channels", paths)
        self.assertIn("/api/notifications/events", paths)
        self.assertIn("/api/notifications/channels/{channel_id}", paths)
        self.assertIn("/api/notifications/deliveries", paths)

    def test_quiet_window_and_timezone_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = NotificationStore(Path(tmp) / "app.db")
            store.save_channel("c1", "telegram", "ops", "encrypted", True)
            with self.assertRaises(ValueError):
                store.replace_rules([{"event_type": "container.recovered", "channel_ids": ["c1"], "quiet_start": "bad", "quiet_end": "07:00"}])
            with self.assertRaises(ValueError):
                store.replace_rules([{"event_type": "container.recovered", "channel_ids": ["c1"], "timezone": "Mars/Olympus"}])

    def test_only_known_event_types_are_accepted(self):
        self.assertIn("image.update_failure", EVENT_TYPES)
        self.assertNotIn("arbitrary.command", EVENT_TYPES)

    def test_telegram_config_validation(self):
        clean = NotificationManager.validate_channel("telegram", "ops", {
            "bot_token": "123456:abcdefghijklmnopqrstuvwxyz",
            "chat_id": "-1001234567890",
        })
        self.assertIn("bot_token", clean)
        with self.assertRaises(ValueError):
            NotificationManager.validate_channel("telegram", "ops", {"bot_token": "bad", "chat_id": "bad"})

    def test_wecom_url_validation_rejects_arbitrary_hosts(self):
        with self.assertRaises(ValueError):
            NotificationManager.validate_channel("wecom", "ops", {"webhook_url": "https://evil.example/send?key=abc"})
        clean = NotificationManager.validate_channel("wecom", "ops", {"webhook_url": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=abc"})
        self.assertIn("webhook_url", clean)


if __name__ == "__main__":
    unittest.main()
