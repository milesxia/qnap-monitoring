from __future__ import annotations

import sys
import tempfile
import unittest
import sqlite3
from pathlib import Path

PAYLOAD_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PAYLOAD_ROOT))

from app.services.navigation_discovery import NavigationDiscovery
from app.storage.navigation_db import NavigationError, NavigationStore, validate_http_url


class NavigationStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = NavigationStore(Path(self.temp.name) / "app.db")

    def tearDown(self):
        self.temp.cleanup()

    def test_schema_initialization_is_idempotent_and_additive(self):
        self.store.initialize()
        self.store.initialize()
        groups = self.store.list_groups()
        cards = self.store.list_cards(include_hidden=True)
        self.assertEqual(groups, [])
        self.assertEqual(cards, [])
        with sqlite3.connect(self.store.path) as conn:
            version = conn.execute("SELECT version FROM navigation_schema_version WHERE singleton=1").fetchone()[0]
        self.assertEqual(version, 1)

    def test_migrates_legacy_v11_navigation_tables_without_rebuilding_rows(self):
        legacy_path = Path(self.temp.name) / "legacy.db"
        with sqlite3.connect(legacy_path) as conn:
            conn.executescript("""
                CREATE TABLE navigation_groups (
                    group_id TEXT PRIMARY KEY, name TEXT NOT NULL, visibility INTEGER NOT NULL DEFAULT 1,
                    created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL
                );
                CREATE TABLE navigation_cards (
                    card_id TEXT PRIMARY KEY, node_id TEXT NOT NULL DEFAULT 'local', container_id TEXT,
                    card_type TEXT NOT NULL, title TEXT NOT NULL, group_id TEXT, icon_ref TEXT,
                    internal_url TEXT, external_url TEXT, url_source TEXT NOT NULL DEFAULT 'manual',
                    manual_lock INTEGER NOT NULL DEFAULT 0, hidden INTEGER NOT NULL DEFAULT 0,
                    desktop_layout_json TEXT NOT NULL DEFAULT '{}', mobile_layout_json TEXT NOT NULL DEFAULT '{}',
                    settings_json TEXT NOT NULL DEFAULT '{}', created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL
                );
                INSERT INTO navigation_groups(group_id,name,visibility,created_at,updated_at) VALUES('g1','既有分组',1,1,1);
                INSERT INTO navigation_cards(card_id,node_id,container_id,card_type,title,group_id,created_at,updated_at)
                VALUES('c1','local',NULL,'custom','既有卡片','g1',1,1);
            """)
        legacy_store = NavigationStore(legacy_path)
        existing = legacy_store.get_card("c1")
        self.assertEqual(existing["title"], "既有卡片")
        self.assertEqual(existing["group_id"], "g1")
        self.assertEqual(existing["sort_order"], 0)
        created = legacy_store.create_card({"title": "新卡片"})
        self.assertEqual(created["title"], "新卡片")

    def test_create_group_and_reject_duplicate_name_case_insensitively(self):
        group = self.store.create_group("媒体", 10, True)
        self.assertEqual(group["name"], "媒体")
        with self.assertRaises(NavigationError) as ctx:
            self.store.create_group("媒体")
        self.assertEqual(ctx.exception.status_code, 409)

    def test_update_group(self):
        group = self.store.create_group("系统")
        updated = self.store.update_group(group["group_id"], {"sort_order": 5, "visibility": False})
        self.assertEqual(updated["sort_order"], 5)
        self.assertFalse(updated["visibility"])

    def test_delete_group_unassigns_cards_without_deleting_them(self):
        group = self.store.create_group("工具")
        card = self.store.create_card({"title": "服务", "card_type": "custom", "group_id": group["group_id"]})
        result = self.store.delete_group(group["group_id"])
        self.assertEqual(result["cards_unassigned"], 1)
        saved = self.store.get_card(card["card_id"])
        self.assertIsNone(saved["group_id"])

    def test_create_custom_card(self):
        card = self.store.create_card({"title": "文档", "card_type": "custom", "internal_url": "https://docs.example.com"})
        self.assertEqual(card["card_type"], "custom")
        self.assertEqual(card["internal_url"], "https://docs.example.com")
        self.assertEqual(card["url_source"], "manual")

    def test_create_container_card_requires_valid_id(self):
        with self.assertRaises(NavigationError):
            self.store.create_card({"title": "容器", "card_type": "container", "container_id": "bad"})

    def test_container_card_identity_is_unique(self):
        container_id = "a" * 64
        self.store.create_card({"title": "容器", "card_type": "container", "container_id": container_id})
        with self.assertRaises(NavigationError) as ctx:
            self.store.create_card({"title": "重复", "card_type": "container", "container_id": container_id})
        self.assertEqual(ctx.exception.status_code, 409)

    def test_rejects_javascript_and_embedded_credentials_urls(self):
        for value in ("javascript:alert(1)", "file:///etc/passwd", "https://user:pass@example.com"):
            with self.subTest(value=value), self.assertRaises(NavigationError):
                validate_http_url(value)

    def test_rejects_invalid_group_reference(self):
        with self.assertRaises(NavigationError) as ctx:
            self.store.create_card({"title": "x", "group_id": "missing"})
        self.assertEqual(ctx.exception.status_code, 404)

    def test_hidden_cards_are_excluded_by_default(self):
        visible = self.store.create_card({"title": "显示", "hidden": False})
        hidden = self.store.create_card({"title": "隐藏", "hidden": True})
        self.assertEqual([x["card_id"] for x in self.store.list_cards()], [visible["card_id"]])
        self.assertEqual({x["card_id"] for x in self.store.list_cards(include_hidden=True)}, {visible["card_id"], hidden["card_id"]})

    def test_card_update_uses_optimistic_concurrency(self):
        card = self.store.create_card({"title": "旧标题"})
        updated = self.store.update_card(card["card_id"], {"title": "新标题"}, card["updated_at"])
        self.assertEqual(updated["title"], "新标题")
        with self.assertRaises(NavigationError) as ctx:
            self.store.update_card(card["card_id"], {"title": "覆盖"}, card["updated_at"])
        self.assertEqual(ctx.exception.status_code, 409)

    def test_update_preserves_unmodified_manual_fields(self):
        card = self.store.create_card({"title": "服务", "internal_url": "http://nas.local:8080", "manual_lock": True})
        updated = self.store.update_card(card["card_id"], {"hidden": True})
        self.assertEqual(updated["internal_url"], "http://nas.local:8080")
        self.assertTrue(updated["manual_lock"])

    def test_card_layout_and_settings_are_objects(self):
        card = self.store.create_card({"title": "布局", "desktop_layout": {"size": "large"}, "mobile_layout": {"columns": 1}, "settings": {"show_status": True}})
        self.assertEqual(card["desktop_layout"]["size"], "large")
        self.assertEqual(card["mobile_layout"]["columns"], 1)
        self.assertTrue(card["settings"]["show_status"])

    def test_rejects_oversized_settings(self):
        with self.assertRaises(NavigationError):
            self.store.create_card({"title": "超大", "settings": {"blob": "x" * 20000}})

    def test_rejects_secrets_in_navigation_settings(self):
        with self.assertRaises(NavigationError) as ctx:
            self.store.create_card({"title": "凭据", "settings": {"api_token": "do-not-store"}})
        self.assertEqual(ctx.exception.code, "sensitive_navigation_setting")

    def test_rejects_remote_node_until_agent_support_exists(self):
        with self.assertRaises(NavigationError) as ctx:
            self.store.create_card({"title": "远端", "node_id": "remote-1"})
        self.assertEqual(ctx.exception.code, "unsupported_navigation_node")

    def test_rejects_unsafe_icon_reference(self):
        with self.assertRaises(NavigationError):
            self.store.create_card({"title": "图标", "icon_ref": "data:image/svg+xml,<svg>"})

    def test_delete_card_is_metadata_only(self):
        card = self.store.create_card({"title": "仅删除导航"})
        result = self.store.delete_card(card["card_id"])
        self.assertTrue(result["deleted"])
        with self.assertRaises(NavigationError):
            self.store.get_card(card["card_id"])


class NavigationDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = NavigationStore(Path(self.temp.name) / "app.db")
        self.discovery = NavigationDiscovery(self.store)

    def tearDown(self):
        self.temp.cleanup()

    class Engine:
        def __init__(self, items):
            self.items = items

        def list_containers(self, limit=100):
            return {"items": self.items[:limit], "count": len(self.items), "limit": limit, "truncated": False}

    def test_published_port_does_not_imply_http(self):
        engine = self.Engine([{
            "id": "a" * 64, "names": ["database"], "image": "postgres:16", "state": "running",
            "ports": [{"PrivatePort": 5432, "PublicPort": 5432, "Type": "tcp"}], "labels": {},
        }])
        result = self.discovery.candidates(engine)
        candidate = result["items"][0]
        self.assertIsNone(candidate["suggested_url"])
        self.assertFalse(candidate["web_capable_explicit"])
        self.assertTrue(candidate["review_required"])

    def test_explicit_web_label_and_url_are_used(self):
        engine = self.Engine([{
            "id": "b" * 64, "names": ["paperless"], "image": "paperless:latest", "state": "running",
            "ports": [{"PrivatePort": 8000, "PublicPort": 18000, "Type": "tcp"}],
            "labels": {"qnap.monitoring.web": "true", "qnap.monitoring.url": "http://nas.local:18000", "qnap.monitoring.title": "Paperless", "qnap.monitoring.group": "文档"},
        }])
        candidate = self.discovery.candidates(engine)["items"][0]
        self.assertTrue(candidate["web_capable_explicit"])
        self.assertEqual(candidate["suggested_url"], "http://nas.local:18000")
        self.assertEqual(candidate["title"], "Paperless")
        self.assertEqual(candidate["suggested_group"], "文档")
        self.assertFalse(candidate["review_required"])

    def test_invalid_explicit_url_is_not_suggested(self):
        engine = self.Engine([{
            "id": "c" * 64, "names": ["bad"], "image": "bad:latest", "state": "running",
            "ports": [], "labels": {"qnap.monitoring.web": "true", "qnap.monitoring.url": "javascript:alert(1)"},
        }])
        candidate = self.discovery.candidates(engine)["items"][0]
        self.assertIsNone(candidate["suggested_url"])
        self.assertTrue(candidate["review_required"])

    def test_unsafe_icon_label_is_not_returned(self):
        engine = self.Engine([{
            "id": "f" * 64, "names": ["icon-test"], "image": "x", "state": "running",
            "ports": [], "labels": {"qnap.monitoring.icon": "data:image/svg+xml,<svg>"},
        }])
        candidate = self.discovery.candidates(engine)["items"][0]
        self.assertIsNone(candidate["suggested_icon"])

    def test_hide_label_is_reported_but_does_not_delete_card(self):
        engine = self.Engine([{
            "id": "d" * 64, "names": ["redis"], "image": "redis:7", "state": "running",
            "ports": [], "labels": {"qnap.monitoring.hide": "true"},
        }])
        candidate = self.discovery.candidates(engine)["items"][0]
        self.assertTrue(candidate["hidden_by_label"])
        self.assertFalse(candidate["review_required"])

    def test_configured_card_is_marked_without_overwriting_it(self):
        container_id = "e" * 64
        card = self.store.create_card({"title": "手动标题", "card_type": "container", "container_id": container_id, "internal_url": "https://manual.example.com", "manual_lock": True})
        engine = self.Engine([{"id": container_id, "names": ["auto-name"], "image": "x", "state": "running", "ports": [], "labels": {"qnap.monitoring.title": "自动标题"}}])
        candidate = self.discovery.candidates(engine)["items"][0]
        self.assertTrue(candidate["configured"])
        self.assertEqual(candidate["configured_card_id"], card["card_id"])
        saved = self.store.get_card(card["card_id"])
        self.assertEqual(saved["title"], "手动标题")
        self.assertEqual(saved["internal_url"], "https://manual.example.com")

    def test_engine_unavailable_is_reported_not_fabricated(self):
        result = self.discovery.candidates(None)
        self.assertFalse(result["available"])
        self.assertEqual(result["items"], [])


class NavigationApiContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = (PAYLOAD_ROOT / "app/api/navigation.py").read_text(encoding="utf-8")

    def test_navigation_read_and_group_routes_registered(self):
        for route in (
            'APIRouter(prefix="/api/navigation"',
            '@router.get("/groups")',
            '@router.post("/groups"',
            '@router.patch("/groups/{group_id}")',
            '@router.delete("/groups/{group_id}")',
        ):
            with self.subTest(route=route):
                self.assertIn(route, self.source)

    def test_navigation_card_and_discovery_routes_registered(self):
        for route in (
            '@router.get("/cards")',
            '@router.post("/cards"',
            '@router.post("/cards/from-container"',
            '@router.patch("/cards/{card_id}")',
            '@router.delete("/cards/{card_id}")',
            '@router.get("/candidates")',
            '@router.post("/discovery/reconcile")',
        ):
            with self.subTest(route=route):
                self.assertIn(route, self.source)


if __name__ == "__main__":
    unittest.main()
