from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path.cwd()
sys.path.insert(0, str(REPO_ROOT))

from app.api.navigation_discovery_state import router
from app.services.navigation_reconciliation import NavigationReconciliation
from app.storage.navigation_db import NavigationStore
from app.storage.navigation_discovery_db import NavigationDiscoveryStore, candidate_identity


class FakeEngine:
    def __init__(self, items=None, *, truncated=False, error=None):
        self.items = list(items or [])
        self.truncated = truncated
        self.error = error

    def list_containers(self, limit=200):
        if self.error:
            raise self.error
        return {"items": self.items[:limit], "count": len(self.items), "limit": limit, "truncated": self.truncated}


def container(container_id, name, labels=None, image="example/app:1", state="running"):
    return {
        "id": container_id,
        "names": ["/" + name],
        "image": image,
        "state": state,
        "status": "Up 2 hours",
        "labels": labels or {},
        "ports": [{"PrivatePort": 8080, "PublicPort": 18080, "Type": "tcp"}],
    }


class NavigationDiscoveryStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "app.db"
        self.store = NavigationDiscoveryStore(self.path)

    def tearDown(self):
        self.temp.cleanup()

    def sample(self, container_id="a" * 64):
        return {
            "node_id": "local", "container_id": container_id, "name": "web", "image": "example/web:1",
            "state": "running", "status": "Up", "title": "Web", "group_name": None,
            "icon_ref": None, "suggested_internal_url": None, "suggested_external_url": None,
            "web_capable": False, "hidden_by_label": False, "fingerprint": "f" * 64,
            "metadata": {"ports": [], "web_capable_explicit": False},
        }

    def test_schema_is_idempotent_and_additive(self):
        NavigationStore(self.path)
        self.store.initialize()
        self.store.initialize()
        with sqlite3.connect(self.path) as conn:
            version = conn.execute("SELECT version FROM navigation_discovery_schema_version WHERE singleton=1").fetchone()[0]
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertEqual(version, 1)
        self.assertIn("navigation_discovery_candidates", tables)
        self.assertIn("navigation_cards", tables)

    def test_upsert_is_idempotent_and_identity_is_stable(self):
        item = self.sample()
        first = self.store.upsert_snapshot([item], inventory_complete=True)
        second = self.store.upsert_snapshot([item], inventory_complete=True)
        rows = self.store.list_candidates()
        self.assertEqual(first["inserted"], 1)
        self.assertEqual(second["inserted"], 0)
        self.assertEqual(second["updated"], 1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["candidate_id"], candidate_identity("local", item["container_id"]))

    def test_ignore_and_accept_lifecycle_states_are_sticky(self):
        item = self.sample()
        self.store.upsert_snapshot([item], inventory_complete=True)
        candidate_id = candidate_identity("local", item["container_id"])
        self.store.set_lifecycle(candidate_id, "ignored")
        item["title"] = "Changed"
        item["fingerprint"] = "e" * 64
        self.store.upsert_snapshot([item], inventory_complete=True)
        self.assertEqual(self.store.get_candidate(candidate_id)["lifecycle_state"], "ignored")

    def test_truncated_inventory_does_not_mark_missing(self):
        item = self.sample()
        self.store.upsert_snapshot([item], inventory_complete=True)
        result = self.store.upsert_snapshot([], inventory_complete=False)
        self.assertEqual(result["marked_missing"], 0)
        self.assertEqual(self.store.list_candidates()[0]["presence_state"], "active")

    def test_complete_inventory_marks_missing_without_deleting_record(self):
        item = self.sample()
        self.store.upsert_snapshot([item], inventory_complete=True)
        result = self.store.upsert_snapshot([], inventory_complete=True)
        self.assertEqual(result["marked_missing"], 1)
        rows = self.store.list_candidates(presence_state="missing")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["container_id"], item["container_id"])

    def test_raw_labels_are_never_persisted(self):
        item = self.sample()
        item["metadata"] = {"ports": [], "web_capable_explicit": False}
        self.store.upsert_snapshot([item], inventory_complete=True)
        with sqlite3.connect(self.path) as conn:
            raw = conn.execute("SELECT metadata_json FROM navigation_discovery_candidates").fetchone()[0]
        self.assertNotIn("password", raw.lower())
        self.assertNotIn("labels", raw.lower())


class NavigationReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        db = Path(self.temp.name) / "app.db"
        self.navigation = NavigationStore(db)
        self.discovery = NavigationDiscoveryStore(db)
        self.service = NavigationReconciliation(self.discovery, self.navigation)
        self.group = self.navigation.create_group("Media", 10, True)

    def tearDown(self):
        self.temp.cleanup()

    def test_preview_does_not_persist_candidates_or_create_cards(self):
        engine = FakeEngine([container("a" * 64, "web", {"qnap.monitoring.web": "true"})])
        result = self.service.reconcile(engine, apply=False)
        self.assertTrue(result["preview_only"])
        self.assertEqual(result["inserted"], 1)
        self.assertEqual(self.discovery.list_candidates(), [])
        self.assertEqual(self.navigation.list_cards(include_hidden=True), [])

    def test_apply_persists_pending_candidate_but_does_not_create_card(self):
        engine = FakeEngine([container("b" * 64, "web", {"qnap.monitoring.web": "true"})])
        result = self.service.reconcile(engine, apply=True)
        self.assertEqual(result["inserted"], 1)
        self.assertEqual(len(self.discovery.list_candidates()), 1)
        self.assertEqual(self.navigation.list_cards(include_hidden=True), [])

    def test_non_web_container_never_gets_suggested_url_from_published_port(self):
        engine = FakeEngine([container("c" * 64, "database")])
        result = self.service.reconcile(engine, apply=True)
        candidate = self.discovery.list_candidates()[0]
        self.assertEqual(result["inserted"], 1)
        self.assertFalse(candidate["web_capable"])
        self.assertIsNone(candidate["suggested_internal_url"])

    def test_explicit_web_label_and_url_are_validated(self):
        engine = FakeEngine([container("d" * 64, "web", {
            "qnap.monitoring.web": "true", "qnap.monitoring.url": "http://192.168.1.20:18080",
            "qnap.monitoring.external_url": "https://media.example.com", "qnap.monitoring.group": "Media",
        })])
        self.service.reconcile(engine, apply=True)
        candidate = self.discovery.list_candidates()[0]
        self.assertEqual(candidate["suggested_internal_url"], "http://192.168.1.20:18080")
        self.assertEqual(candidate["suggested_external_url"], "https://media.example.com")
        self.assertEqual(candidate["group_name"], "Media")

    def test_invalid_url_and_icon_are_ignored_not_exposed(self):
        engine = FakeEngine([container("e" * 64, "bad", {
            "qnap.monitoring.web": "true", "qnap.monitoring.url": "javascript:alert(1)",
            "qnap.monitoring.icon": "../../etc/passwd",
        })])
        self.service.reconcile(engine, apply=True)
        candidate = self.discovery.list_candidates()[0]
        self.assertIsNone(candidate["suggested_internal_url"])
        self.assertIsNone(candidate["icon_ref"])

    def test_hidden_label_creates_suppressed_candidate(self):
        engine = FakeEngine([container("f" * 64, "redis", {"qnap.monitoring.hide": "true"})])
        self.service.reconcile(engine, apply=True)
        candidate = self.discovery.list_candidates()[0]
        self.assertTrue(candidate["hidden_by_label"])
        self.assertEqual(candidate["lifecycle_state"], "suppressed")

    def test_accept_creates_card_only_after_explicit_action(self):
        engine = FakeEngine([container("1" * 64, "web", {
            "qnap.monitoring.web": "true", "qnap.monitoring.url": "http://192.168.1.20:18080",
            "qnap.monitoring.group": "Media",
        })])
        self.service.reconcile(engine, apply=True)
        candidate = self.discovery.list_candidates()[0]
        result = self.service.accept(candidate["candidate_id"])
        self.assertEqual(result["card"]["container_id"], "1" * 64)
        self.assertEqual(result["card"]["group_id"], self.group["group_id"])
        self.assertEqual(result["card"]["url_source"], "auto")
        self.assertEqual(self.discovery.get_candidate(candidate["candidate_id"])["lifecycle_state"], "accepted")

    def test_manual_overrides_are_preserved_and_marked_manual(self):
        engine = FakeEngine([container("2" * 64, "web", {
            "qnap.monitoring.web": "true", "qnap.monitoring.url": "http://192.168.1.20:18080",
        })])
        self.service.reconcile(engine, apply=True)
        candidate = self.discovery.list_candidates()[0]
        result = self.service.accept(candidate["candidate_id"], {
            "title": "My Manual Title", "internal_url": "https://manual.example.com", "manual_lock": True,
        })
        self.assertEqual(result["card"]["title"], "My Manual Title")
        self.assertEqual(result["card"]["internal_url"], "https://manual.example.com")
        self.assertEqual(result["card"]["url_source"], "manual")
        self.assertTrue(result["card"]["manual_lock"])

    def test_accept_is_idempotent_for_existing_card(self):
        engine = FakeEngine([container("3" * 64, "web")])
        self.service.reconcile(engine, apply=True)
        candidate = self.discovery.list_candidates()[0]
        first = self.service.accept(candidate["candidate_id"])
        second = self.service.accept(candidate["candidate_id"])
        self.assertFalse(first.get("already_accepted", False))
        self.assertTrue(second["already_accepted"])
        self.assertEqual(len(self.navigation.list_cards(include_hidden=True)), 1)

    def test_ignore_is_sticky_and_reopen_is_explicit(self):
        engine = FakeEngine([container("4" * 64, "db")])
        self.service.reconcile(engine, apply=True)
        candidate = self.discovery.list_candidates()[0]
        self.service.ignore(candidate["candidate_id"])
        self.service.reconcile(engine, apply=True)
        self.assertEqual(self.discovery.get_candidate(candidate["candidate_id"])["lifecycle_state"], "ignored")
        self.service.reopen(candidate["candidate_id"])
        self.assertEqual(self.discovery.get_candidate(candidate["candidate_id"])["lifecycle_state"], "pending")

    def test_unavailable_engine_does_not_change_discovery_state(self):
        engine = FakeEngine([container("5" * 64, "db")])
        self.service.reconcile(engine, apply=True)
        before = self.discovery.list_candidates()
        result = self.service.reconcile(None, apply=True)
        self.assertFalse(result["available"])
        self.assertEqual(self.discovery.list_candidates(), before)

    def test_truncated_snapshot_does_not_mark_unseen_candidates_missing(self):
        first = FakeEngine([container("6" * 64, "one"), container("7" * 64, "two")])
        self.service.reconcile(first, apply=True)
        partial = FakeEngine([container("6" * 64, "one")], truncated=True)
        result = self.service.reconcile(partial, apply=True)
        self.assertEqual(result["marked_missing"], 0)
        self.assertEqual(len(self.discovery.list_candidates(presence_state="active")), 2)

    def test_missing_candidate_cannot_be_accepted(self):
        engine = FakeEngine([container("8" * 64, "gone")])
        self.service.reconcile(engine, apply=True)
        candidate = self.discovery.list_candidates()[0]
        self.service.reconcile(FakeEngine([]), apply=True)
        with self.assertRaises(Exception) as ctx:
            self.service.accept(candidate["candidate_id"])
        self.assertEqual(getattr(ctx.exception, "code", None), "candidate_not_active")

    def test_raw_sensitive_labels_are_not_returned_or_persisted(self):
        engine = FakeEngine([container("9" * 64, "app", {
            "qnap.monitoring.web": "true", "com.example.password": "secret-value",
            "qnap.monitoring.title": "Safe title",
        })])
        self.service.reconcile(engine, apply=True)
        candidate = self.discovery.list_candidates()[0]
        self.assertNotIn("secret-value", str(candidate))
        self.assertNotIn("com.example.password", str(candidate))


class NavigationDiscoveryApiContractTests(unittest.TestCase):
    def test_router_imports_and_registers_authenticated_discovery_routes(self):
        paths = {route.path for route in router.routes}
        self.assertIn("/api/navigation/discovery-state/candidates", paths)
        self.assertIn("/api/navigation/discovery-state/reconcile", paths)
        self.assertIn("/api/navigation/discovery-state/candidates/{candidate_id}/accept", paths)
        self.assertIn("/api/navigation/discovery-state/candidates/{candidate_id}/ignore", paths)
        self.assertIn("/api/navigation/discovery-state/candidates/{candidate_id}/reopen", paths)
        self.assertEqual(len(paths), 5)

    def test_main_app_mounts_discovery_state_router(self):
        from app.main import app
        paths = {route.path for route in app.routes if hasattr(route, "path")}
        self.assertIn("/api/navigation/discovery-state/candidates", paths)
        self.assertIn("/api/navigation/discovery-state/reconcile", paths)
        self.assertIn("/api/navigation/discovery-state/candidates/{candidate_id}/accept", paths)


if __name__ == "__main__":
    unittest.main()
