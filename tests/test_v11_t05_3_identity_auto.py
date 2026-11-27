from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from app.services.navigation_reconciliation import NavigationReconciliation
from app.services.navigation_identity import NavigationIdentityService, identity_from_item
from app.storage.navigation_db import NavigationStore
from app.storage.navigation_discovery_db import NavigationDiscoveryStore, candidate_identity
from app.storage.navigation_identity_db import NavigationIdentityStore

OLD_ID = "a" * 64
NEW_ID = "b" * 64
OTHER_ID = "c" * 64


class FakeEngine:
    def __init__(self, items=None, truncated=False):
        self.items = list(items or [])
        self.truncated = truncated

    def list_containers(self, limit=200):
        return {"items": self.items[:limit], "truncated": self.truncated, "limit": limit}


class IdentityAutoDetectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "app.db"
        self.navigation = NavigationStore(self.db_path)
        self.identities = NavigationIdentityStore(self.db_path)
        self.discovery = NavigationDiscoveryStore(self.db_path)
        self.group = self.navigation.create_group("Media", sort_order=2)

    def tearDown(self):
        self.temp.cleanup()

    def old_container(self):
        return {
            "id": OLD_ID,
            "names": ["/emby"],
            "image": "emby/embyserver:4.8.10.0",
            "state": "running",
            "status": "Up 3 days",
            "ports": [{"PrivatePort": 8096, "PublicPort": 18096, "Type": "tcp"}],
            "Mounts": [{"Type": "bind", "Source": "/share/Container/emby/config", "Destination": "/config", "RW": True}],
            "NetworkSettings": {"Networks": {"bridge": {}}},
            "labels": {},
        }

    def create_accepted_standalone_card(self, item=None):
        item = item or self.old_container()
        service = NavigationReconciliation(self.discovery, self.navigation, self.identities)
        service.reconcile(FakeEngine([item]), apply=True)
        candidate_id = candidate_identity("local", item["id"])
        accepted = service.accept(candidate_id, {
            "title": "My Emby",
            "group_id": self.group["group_id"],
            "icon_ref": "https://example.com/emby.png",
            "internal_url": "http://192.168.10.20:8096",
            "external_url": "https://media.example.com",
            "manual_lock": True,
        })
        return service, accepted["card"]

    def test_standalone_container_gets_app_owned_identity_without_custom_labels(self):
        item = self.old_container()
        identity = identity_from_item(item)
        self.assertEqual(identity["identity_source"], "container_metadata")
        self.assertTrue(identity["identity_key"].startswith("container-name:"))
        self.assertNotIn("qnap.monitoring.app-id", item["labels"])

    def test_update_rebinds_standalone_container_without_yaml_label_patch(self):
        service, card = self.create_accepted_standalone_card()
        # Simulate a card accepted by the previous T05.3 V2 release, which did not
        # create a stable identity record for standalone containers without labels.
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("DELETE FROM navigation_container_identities WHERE card_id=?", (card["card_id"],))
            conn.commit()
        replacement = self.old_container()
        replacement.update({"id": NEW_ID, "image": "emby/embyserver:4.8.11.0", "status": "Up 2 minutes"})
        result = service.reconcile(FakeEngine([replacement]), apply=True)
        self.assertEqual(result["identity_reconciliation"]["rebound"], 1)
        updated = self.navigation.get_card(card["card_id"])
        self.assertEqual(updated["container_id"], NEW_ID)
        self.assertEqual(updated["card_id"], card["card_id"])
        for field in ("title", "group_id", "icon_ref", "internal_url", "external_url", "manual_lock", "desktop_layout", "mobile_layout", "settings"):
            self.assertEqual(updated[field], card[field], field)
        mapping = self.identities.get_by_card(card["card_id"])
        self.assertEqual(mapping["identity_source"], "container_metadata")
        self.assertTrue(mapping["fingerprint"]["image_repo"].endswith("emby/embyserver"))

    def test_renamed_standalone_container_can_match_strong_runtime_fingerprint(self):
        service, card = self.create_accepted_standalone_card()
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("DELETE FROM navigation_container_identities WHERE card_id=?", (card["card_id"],))
            conn.commit()
        replacement = self.old_container()
        replacement.update({"id": NEW_ID, "names": ["/emby-server-new"], "image": "emby/embyserver:4.8.11.0"})
        result = service.reconcile(FakeEngine([replacement]), apply=True)
        self.assertEqual(result["identity_reconciliation"]["rebound"], 1)
        self.assertEqual(self.navigation.get_card(card["card_id"])["container_id"], NEW_ID)

    def test_manually_created_card_is_auto_rebound_without_discovery_accept(self):
        card = self.navigation.create_card({
            "card_type": "container", "node_id": "local", "container_id": OLD_ID,
            "title": "Manual Emby", "internal_url": "http://192.168.10.20:8096",
            "external_url": "https://media.example.com", "manual_lock": True,
            "icon_ref": "https://example.com/emby.png", "group_id": self.group["group_id"],
        })
        service = NavigationReconciliation(self.discovery, self.navigation, self.identities)
        service.reconcile(FakeEngine([self.old_container()]), apply=True)
        self.assertIsNotNone(self.identities.get_by_card(card["card_id"]))
        replacement = self.old_container()
        replacement.update({"id": NEW_ID, "names": ["/emby-renamed"], "image": "emby/embyserver:4.8.12.0"})
        result = service.reconcile(FakeEngine([replacement]), apply=True)
        self.assertEqual(result["identity_reconciliation"]["rebound"], 1)
        updated = self.navigation.get_card(card["card_id"])
        self.assertEqual(updated["container_id"], NEW_ID)
        self.assertEqual(updated["card_id"], card["card_id"])
        self.assertEqual(updated["internal_url"], card["internal_url"])
        self.assertEqual(updated["external_url"], card["external_url"])

    def test_ambiguous_replacement_is_not_auto_bound(self):
        service, card = self.create_accepted_standalone_card()
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("DELETE FROM navigation_container_identities WHERE card_id=?", (card["card_id"],))
            conn.commit()
        first = self.old_container()
        first.update({"id": NEW_ID, "image": "emby/embyserver:4.8.11.0"})
        second = self.old_container()
        second.update({"id": OTHER_ID, "image": "emby/embyserver:4.8.11.0"})
        result = service.reconcile(FakeEngine([first, second]), apply=True)
        self.assertEqual(result["identity_reconciliation"]["rebound"], 0)
        self.assertGreaterEqual(result["identity_reconciliation"]["ambiguous"], 1)
        self.assertEqual(self.navigation.get_card(card["card_id"])["container_id"], OLD_ID)

    def test_unrelated_container_is_not_matched_by_name_alone(self):
        service, card = self.create_accepted_standalone_card()
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("DELETE FROM navigation_container_identities WHERE card_id=?", (card["card_id"],))
            conn.commit()
        unrelated = {
            "id": NEW_ID,
            "names": ["/emby"],
            "image": "postgres:17",
            "state": "running",
            "ports": [{"PrivatePort": 5432, "PublicPort": 15432, "Type": "tcp"}],
            "Mounts": [],
            "labels": {},
        }
        result = service.reconcile(FakeEngine([unrelated]), apply=True)
        self.assertEqual(result["identity_reconciliation"]["rebound"], 0)
        self.assertEqual(self.navigation.get_card(card["card_id"])["container_id"], OLD_ID)

    def test_existing_v2_identity_database_migrates_without_losing_bindings(self):
        temp = tempfile.TemporaryDirectory()
        try:
            path = Path(temp.name) / "app.db"
            nav = NavigationStore(path)
            group = nav.create_group("Old", sort_order=1)
            card = nav.create_card({"card_type": "container", "node_id": "local", "container_id": OLD_ID, "title": "Old app", "group_id": group["group_id"]})
            with sqlite3.connect(path) as conn:
                conn.executescript("""
                    CREATE TABLE navigation_identity_schema_version (singleton INTEGER PRIMARY KEY CHECK(singleton=1), version INTEGER NOT NULL, updated_at INTEGER NOT NULL);
                    INSERT INTO navigation_identity_schema_version(singleton,version,updated_at) VALUES(1,1,1);
                    CREATE TABLE navigation_container_identities (
                        identity_id TEXT PRIMARY KEY, node_id TEXT NOT NULL DEFAULT 'local', identity_key TEXT NOT NULL,
                        identity_source TEXT NOT NULL CHECK(identity_source IN ('app_label','compose','manual')),
                        card_id TEXT NOT NULL, current_container_id TEXT NOT NULL, project_name TEXT, service_name TEXT,
                        container_name TEXT, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
                        UNIQUE(node_id, identity_key), UNIQUE(node_id, current_container_id), UNIQUE(card_id)
                    );
                    CREATE TABLE navigation_container_identity_history (
                        history_id INTEGER PRIMARY KEY AUTOINCREMENT, identity_id TEXT, node_id TEXT NOT NULL DEFAULT 'local',
                        card_id TEXT NOT NULL, identity_key TEXT, old_container_id TEXT NOT NULL,
                        new_container_id TEXT NOT NULL, reason TEXT NOT NULL, created_at INTEGER NOT NULL
                    );
                """)
                conn.execute("INSERT INTO navigation_container_identities VALUES(?,?,?,?,?,?,?,?,?,?,?)", (
                    "identity-1", "local", "app:old", "app_label", card["card_id"], OLD_ID,
                    None, None, "old-app", 1, 1,
                ))
                conn.commit()
            migrated = NavigationIdentityStore(path)
            binding = migrated.get_by_card(card["card_id"])
            self.assertEqual(binding["identity_key"], "app:old")
            self.assertEqual(binding["fingerprint"], {})
            with sqlite3.connect(path) as conn:
                version = conn.execute("SELECT version FROM navigation_identity_schema_version WHERE singleton=1").fetchone()[0]
                table_sql = conn.execute("SELECT sql FROM sqlite_master WHERE name='navigation_container_identities'").fetchone()[0]
            self.assertEqual(version, 2)
            self.assertIn("container_metadata", table_sql)
            self.assertTrue(list(Path(temp.name).glob("app.db.pre-t05-3-identity-v3-*.bak")))
            new_card = nav.create_card({"card_type": "container", "node_id": "local", "container_id": NEW_ID, "title": "New app"})
            migrated.bind_card(new_card["card_id"], "container-name:new-app", "container_metadata", expected_container_id=NEW_ID, fingerprint={"name": "new-app"})
            self.assertEqual(migrated.get_by_card(new_card["card_id"])["identity_source"], "container_metadata")
        finally:
            temp.cleanup()

    def test_identity_schema_upgrades_to_v2_and_supports_metadata_source(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("SELECT 1")
            conn.commit()
        # The store initializes a new database at schema v2; verify the source enum
        # and fingerprint column needed for the V2-to-V3 app upgrade path.
        with sqlite3.connect(self.db_path) as conn:
            version = conn.execute("SELECT version FROM navigation_identity_schema_version WHERE singleton=1").fetchone()[0]
            columns = {row[1] for row in conn.execute("PRAGMA table_info(navigation_container_identities)")}
            table_sql = conn.execute("SELECT sql FROM sqlite_master WHERE name='navigation_container_identities'").fetchone()[0]
        self.assertEqual(version, 2)
        self.assertIn("fingerprint_json", columns)
        self.assertIn("container_metadata", table_sql)


if __name__ == "__main__":
    unittest.main()
