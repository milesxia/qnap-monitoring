from __future__ import annotations

import sqlite3
import stat
import tempfile
import unittest
from pathlib import Path

from app.services.navigation_identity import NavigationIdentityService, identity_from_labels
from app.services.navigation_reconciliation import NavigationReconciliation
from app.api.navigation_identity import router as identity_router
from app.storage.navigation_discovery_db import NavigationDiscoveryStore, candidate_identity
from app.storage.navigation_db import NavigationStore
from app.storage.navigation_identity_db import NavigationIdentityError, NavigationIdentityStore


OLD_ID = "a" * 64
NEW_ID = "b" * 64
OTHER_ID = "c" * 64


class FakeEngine:
    def __init__(self, items=None, truncated=False):
        self.items = list(items or [])
        self.truncated = truncated

    def list_containers(self, limit=200):
        return {"items": self.items[:limit], "truncated": self.truncated, "limit": limit}


class NavigationIdentityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "app.db"
        self.navigation = NavigationStore(self.db_path)
        self.identities = NavigationIdentityStore(self.db_path)
        self.group = self.navigation.create_group("Media", sort_order=4)
        self.card = self.navigation.create_card({
            "card_type": "container",
            "node_id": "local",
            "container_id": OLD_ID,
            "title": "My Emby",
            "group_id": self.group["group_id"],
            "icon_ref": "https://example.com/emby.png",
            "internal_url": "http://192.168.10.20:8096",
            "external_url": "https://media.example.com",
            "url_source": "manual",
            "manual_lock": True,
            "hidden": False,
            "sort_order": 17,
            "desktop_layout": {"width": 4, "height": 2, "x": 3, "y": 1},
            "mobile_layout": {"width": 2, "height": 1, "x": 0, "y": 2},
            "settings": {"addressing": {"external_url_source": "manual"}, "custom": {"keep": True}},
        })
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""CREATE TABLE navigation_lucky_mappings (
                card_id TEXT PRIMARY KEY, rule_key TEXT, proxy_key TEXT, domain TEXT
            )""")
            conn.execute(
                "INSERT INTO navigation_lucky_mappings(card_id,rule_key,proxy_key,domain) VALUES(?,?,?,?)",
                (self.card["card_id"], "rule-1", "proxy-1", "media.example.com"),
            )
            conn.commit()

    def tearDown(self):
        self.temp.cleanup()

    def test_additive_identity_migration_backs_up_existing_app_database(self):
        backups = list(Path(self.temp.name).glob("app.db.pre-t05-3-identity-*.bak"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(stat.S_IMODE(backups[0].stat().st_mode), 0o600)
        with sqlite3.connect(backups[0]) as conn:
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertIn("navigation_cards", tables)
        self.assertNotIn("navigation_container_identities", tables)

    def test_identity_api_exposes_bind_rebind_history_and_reconcile_routes(self):
        paths = {route.path for route in identity_router.routes}
        self.assertIn("/api/navigation/identity/bindings", paths)
        self.assertIn("/api/navigation/identity/cards/{card_id}/bind", paths)
        self.assertIn("/api/navigation/identity/cards/{card_id}/rebind", paths)
        self.assertIn("/api/navigation/identity/cards/{card_id}/history", paths)
        self.assertIn("/api/navigation/identity/reconcile", paths)

    def test_app_id_label_is_stable_and_compose_labels_are_supported(self):
        self.assertEqual(
            identity_from_labels({"qnap.monitoring.app-id": "Emby-Main"}),
            {"identity_key": "app:emby-main", "identity_source": "app_label"},
        )
        compose_labels = {
            "com.docker.compose.project": "media",
            "com.docker.compose.service": "emby",
            "com.docker.compose.container-number": "1",
            "com.docker.compose.project.working_dir": "/share/Container/media",
        }
        compose = identity_from_labels(compose_labels)
        self.assertTrue(compose["identity_key"].startswith("compose:path-"))
        renamed = identity_from_labels({**compose_labels, "com.docker.compose.project": "new-project-name"})
        self.assertEqual(compose["identity_key"], renamed["identity_key"])
        self.assertEqual(identity_from_labels({"com.qnap-monitoring.app-id": "emby-main"})["identity_key"], "app:emby-main")
        self.assertIsNone(identity_from_labels({"com.docker.compose.project": "media", "com.docker.compose.service": "emby"}))

    def test_rebind_changes_only_container_id_and_preserves_lucky_mapping(self):
        self.identities.bind_card(
            self.card["card_id"], "app:emby-main", "app_label", expected_container_id=OLD_ID
        )
        result = self.identities.rebind_container(
            self.card["card_id"], OLD_ID, NEW_ID,
            identity_key="app:emby-main", identity_source="app_label", reason="test_update",
        )
        after = self.navigation.get_card(self.card["card_id"])
        self.assertEqual(result["status"], "rebound")
        self.assertEqual(after["card_id"], self.card["card_id"])
        self.assertEqual(after["container_id"], NEW_ID)
        for field in (
            "title", "group_id", "icon_ref", "internal_url", "external_url", "url_source", "manual_lock", "hidden",
            "sort_order", "desktop_layout", "mobile_layout", "settings", "created_at",
        ):
            self.assertEqual(after[field], self.card[field], field)
        with sqlite3.connect(self.db_path) as conn:
            mapping = conn.execute(
                "SELECT rule_key,proxy_key,domain FROM navigation_lucky_mappings WHERE card_id=?",
                (self.card["card_id"],),
            ).fetchone()
        self.assertEqual(mapping, ("rule-1", "proxy-1", "media.example.com"))
        history = self.identities.list_history(self.card["card_id"])
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["old_container_id"], OLD_ID)
        self.assertEqual(history[0]["new_container_id"], NEW_ID)

    def test_stale_old_id_is_rejected(self):
        with self.assertRaises(NavigationIdentityError) as ctx:
            self.identities.rebind_container(self.card["card_id"], OTHER_ID, NEW_ID)
        self.assertEqual(ctx.exception.code, "container_binding_conflict")
        self.assertEqual(self.navigation.get_card(self.card["card_id"])["container_id"], OLD_ID)

    def test_rebind_rejects_new_container_already_attached_to_another_card(self):
        self.navigation.create_card({
            "card_type": "container", "node_id": "local", "container_id": NEW_ID,
            "title": "Other app",
        })
        with self.assertRaises(NavigationIdentityError) as ctx:
            self.identities.rebind_container(self.card["card_id"], OLD_ID, NEW_ID)
        self.assertEqual(ctx.exception.code, "new_container_already_bound")

    def test_reconcile_engine_inventory_rebinds_same_stable_app_id(self):
        self.identities.bind_card(
            self.card["card_id"], "app:emby-main", "app_label", expected_container_id=OLD_ID
        )
        engine = FakeEngine([{"id": NEW_ID, "labels": {"qnap.monitoring.app-id": "emby-main"}, "names": ["/emby"]}])
        result = NavigationIdentityService(self.identities, engine).reconcile_engine_inventory()
        self.assertEqual(result["rebound"], 1)
        self.assertEqual(self.navigation.get_card(self.card["card_id"])["container_id"], NEW_ID)

    def test_reconcile_first_binds_existing_cards_with_explicit_labels(self):
        engine = FakeEngine([{"id": OLD_ID, "labels": {"qnap.monitoring.app-id": "emby-main"}, "names": ["/emby"]}])
        result = NavigationIdentityService(self.identities, engine).reconcile_engine_inventory()
        self.assertEqual(result["bound"], 1)
        self.assertEqual(self.identities.get_by_card(self.card["card_id"])["identity_key"], "app:emby-main")

    def test_duplicate_stable_identity_is_not_guessed(self):
        self.identities.bind_card(self.card["card_id"], "app:emby-main", "app_label", expected_container_id=OLD_ID)
        engine = FakeEngine([
            {"id": NEW_ID, "labels": {"qnap.monitoring.app-id": "emby-main"}},
            {"id": OTHER_ID, "labels": {"qnap.monitoring.app-id": "emby-main"}},
        ])
        result = NavigationIdentityService(self.identities, engine).reconcile_engine_inventory()
        self.assertEqual(result["rebound"], 0)
        self.assertGreaterEqual(result["ambiguous"], 1)
        self.assertEqual(self.navigation.get_card(self.card["card_id"])["container_id"], OLD_ID)

    def test_truncated_inventory_never_rebinds(self):
        self.identities.bind_card(self.card["card_id"], "app:emby-main", "app_label", expected_container_id=OLD_ID)
        engine = FakeEngine([{"id": NEW_ID, "labels": {"qnap.monitoring.app-id": "emby-main"}}], truncated=True)
        result = NavigationIdentityService(self.identities, engine).reconcile_engine_inventory()
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(self.navigation.get_card(self.card["card_id"])["container_id"], OLD_ID)

    def test_manual_rebind_requires_confirmation_and_live_container(self):
        engine = FakeEngine([{"id": NEW_ID, "labels": {"qnap.monitoring.app-id": "emby-main"}}])
        service = NavigationIdentityService(self.identities, engine)
        with self.assertRaises(NavigationIdentityError) as ctx:
            service.rebind_confirmed(self.card["card_id"], OLD_ID, NEW_ID, confirm=False)
        self.assertEqual(ctx.exception.code, "confirmation_required")
        result = service.rebind_confirmed(self.card["card_id"], OLD_ID, NEW_ID, confirm=True)
        self.assertEqual(result["status"], "rebound")
        self.assertEqual(self.navigation.get_card(self.card["card_id"])["container_id"], NEW_ID)


    def test_discovery_accept_binds_stable_identity_and_recreation_reuses_same_card(self):
        discovery = NavigationDiscoveryStore(self.db_path)
        service = NavigationReconciliation(discovery, self.navigation, self.identities)
        old_item = {
            "id": OLD_ID,
            "names": ["/emby"],
            "image": "emby/embyserver:latest",
            "state": "running",
            "status": "Up",
            "labels": {
                "qnap.monitoring.web": "true",
                "qnap.monitoring.app-id": "emby-main",
            },
            "ports": [{"PrivatePort": 8096, "PublicPort": 8096, "Type": "tcp"}],
        }
        first = service.reconcile(FakeEngine([old_item]), apply=True)
        self.assertTrue(first["apply"])
        candidate_id = candidate_identity("local", OLD_ID)
        accepted = service.accept(candidate_id)
        original_card_id = accepted["card"]["card_id"]
        self.assertEqual(self.identities.get_by_card(original_card_id)["identity_key"], "app:emby-main")

        new_item = {**old_item, "id": NEW_ID}
        result = service.reconcile(FakeEngine([new_item]), apply=True)
        self.assertEqual(result["identity_reconciliation"]["rebound"], 1)
        updated = self.navigation.get_card(original_card_id)
        self.assertEqual(updated["card_id"], original_card_id)
        self.assertEqual(updated["container_id"], NEW_ID)
        self.assertEqual(updated["internal_url"], accepted["card"]["internal_url"])

    def test_missing_replacement_container_is_rejected(self):
        service = NavigationIdentityService(self.identities, FakeEngine([]))
        with self.assertRaises(NavigationIdentityError) as ctx:
            service.rebind_confirmed(self.card["card_id"], OLD_ID, NEW_ID, confirm=True)
        self.assertEqual(ctx.exception.code, "replacement_container_not_found")


if __name__ == "__main__":
    unittest.main()
