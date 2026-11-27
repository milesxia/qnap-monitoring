from __future__ import annotations

import hashlib
import importlib.util
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from app.storage.navigation_icon_db import NavigationIconStore, NavigationIconStoreError
from app.services.navigation_icon_remote import sanitize_icon

PACKAGE = Path(__file__).resolve().parents[1]
ASSET_ROOT = PACKAGE / "app" / "assets" / "navigation-icons"


class NavigationIconStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "app.db"
        self.store = NavigationIconStore(self.db)

    def tearDown(self):
        self.temp.cleanup()

    def test_cache_round_trip_and_stable_reference(self):
        data = b"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 1 1'><path d='M0 0h1v1z'/></svg>"
        result = self.store.put_icon(data, "image/svg+xml", {"provider": "test", "license": {"spdx": "CC0-1.0"}}, "test", hashlib.sha256(data).hexdigest())
        self.assertTrue(result["icon_ref"].startswith("cache:"))
        loaded = self.store.get_by_ref(result["icon_ref"])
        self.assertEqual(loaded["content"], data)
        self.assertEqual(loaded["metadata"]["provider"], "test")
        self.assertEqual(self.store.stats()["items"], 1)

    def test_referenced_icons_are_not_deleted(self):
        data = b"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 1 1'><path d='M0 0h1v1z'/></svg>"
        result = self.store.put_icon(data, "image/svg+xml", {}, "test", hashlib.sha256(data).hexdigest())
        with sqlite3.connect(self.db) as conn:
            conn.execute("CREATE TABLE navigation_cards(card_id TEXT PRIMARY KEY, icon_ref TEXT)")
            conn.execute("INSERT INTO navigation_cards(card_id,icon_ref) VALUES('card-1',?)", (result["icon_ref"],))
        with self.assertRaises(NavigationIconStoreError) as caught:
            self.store.delete_icon(result["cache_id"])
        self.assertEqual(caught.exception.code, "icon_in_use")
        self.assertIsNotNone(self.store.get_icon(result["cache_id"]))

    def test_lru_evicts_only_unreferenced_cache_items(self):
        self.store.max_cache_bytes = 1024 * 1024
        one = b"a" * (500 * 1024)
        two = b"b" * (500 * 1024)
        three = b"c" * (100 * 1024)
        first = self.store.put_icon(one, "image/png", {}, "test", hashlib.sha256(one).hexdigest())
        second = self.store.put_icon(two, "image/png", {}, "test", hashlib.sha256(two).hexdigest())
        with sqlite3.connect(self.db) as conn:
            conn.execute("CREATE TABLE navigation_cards(card_id TEXT PRIMARY KEY, icon_ref TEXT)")
            conn.execute("INSERT INTO navigation_cards(card_id,icon_ref) VALUES('card-1',?)", (first["icon_ref"],))
            conn.execute("INSERT INTO navigation_cards(card_id,icon_ref) VALUES('card-2',?)", (second["icon_ref"],))
        with self.assertRaises(NavigationIconStoreError) as caught:
            self.store.put_icon(three, "image/png", {}, "test", hashlib.sha256(three).hexdigest())
        self.assertEqual(caught.exception.code, "icon_cache_full")
        self.assertIsNotNone(self.store.get_icon(first["cache_id"]))
        self.assertIsNotNone(self.store.get_icon(second["cache_id"]))

    def test_lru_can_evict_unreferenced_item(self):
        self.store.max_cache_bytes = 1024 * 1024
        one = b"a" * (500 * 1024)
        two = b"b" * (500 * 1024)
        three = b"c" * (100 * 1024)
        first = self.store.put_icon(one, "image/png", {}, "test", hashlib.sha256(one).hexdigest())
        second = self.store.put_icon(two, "image/png", {}, "test", hashlib.sha256(two).hexdigest())
        with sqlite3.connect(self.db) as conn:
            conn.execute("UPDATE navigation_icon_cache SET accessed_at=1 WHERE cache_id=?", (first["cache_id"],))
            conn.execute("UPDATE navigation_icon_cache SET accessed_at=2 WHERE cache_id=?", (second["cache_id"],))
        third = self.store.put_icon(three, "image/png", {}, "test", hashlib.sha256(three).hexdigest())
        self.assertIsNone(self.store.get_icon(first["cache_id"]))
        self.assertIsNotNone(self.store.get_icon(second["cache_id"]))
        self.assertIsNotNone(self.store.get_icon(third["cache_id"]))

    def test_existing_app_database_is_backed_up_before_additive_migration(self):
        migration_db = Path(self.temp.name) / "migration.db"
        with sqlite3.connect(migration_db) as conn:
            conn.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT)")
            conn.execute("INSERT INTO users(username) VALUES('admin')")
        NavigationIconStore(migration_db)
        backups = list(Path(self.temp.name).glob("migration.db.pre-t05-4-icons-*.bak"))
        self.assertEqual(len(backups), 1)
        with sqlite3.connect(backups[0]) as conn:
            self.assertEqual(conn.execute("SELECT username FROM users").fetchone()[0], "admin")
        with sqlite3.connect(migration_db) as conn:
            self.assertIsNotNone(conn.execute("SELECT 1 FROM sqlite_master WHERE name='navigation_icon_cache'").fetchone())
            self.assertEqual(conn.execute("SELECT username FROM users").fetchone()[0], "admin")

    def test_provider_setting_persists(self):
        self.store.set_setting("iconify_base_url", "https://icons.example.net/api")
        self.assertEqual(self.store.get_setting("iconify_base_url"), "https://icons.example.net/api")
        self.assertEqual(self.store.get_setting("missing", "fallback"), "fallback")

    def test_cache_rejects_hash_mismatch(self):
        data = b"safe-icon-bytes"
        with self.assertRaises(NavigationIconStoreError) as caught:
            self.store.put_icon(data, "image/png", {}, "test", "0" * 64)
        self.assertEqual(caught.exception.code, "invalid_icon_hash")

    def test_metadata_size_is_bounded(self):
        data = b"x"
        with self.assertRaises(NavigationIconStoreError) as caught:
            self.store.put_icon(data, "image/png", {"large": "x" * (17 * 1024)}, "test", hashlib.sha256(data).hexdigest())
        self.assertEqual(caught.exception.code, "icon_metadata_too_large")


class BuiltinCatalogTests(unittest.TestCase):
    def test_all_bundled_assets_match_catalog_hashes_and_sanitizer(self):
        catalog = json.loads((ASSET_ROOT / "catalog.json").read_text(encoding="utf-8"))
        self.assertEqual(len(catalog["icons"]), 45)
        seen = set()
        for item in catalog["icons"]:
            self.assertNotIn(item["id"], seen)
            seen.add(item["id"])
            relative = Path(item["file"])
            self.assertFalse(relative.is_absolute())
            self.assertNotIn("..", relative.parts)
            path = ASSET_ROOT / relative
            data = path.read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), item["sha256"])
            sanitized, mime = sanitize_icon(data, item["mime_type"])
            self.assertEqual(mime, item["mime_type"])
            self.assertTrue(sanitized)
            self.assertIn("license", item)
        self.assertIn("simple-icons-CC0-1.0.txt", {p.name for p in (ASSET_ROOT / "licenses").iterdir()})
        self.assertIn("dashboard-icons-Apache-2.0.txt", {p.name for p in (ASSET_ROOT / "licenses").iterdir()})

    def test_generic_fallback_icons_are_present(self):
        catalog = json.loads((ASSET_ROOT / "catalog.json").read_text(encoding="utf-8"))
        ids = {item["id"] for item in catalog["icons"]}
        self.assertTrue({"service", "container", "database", "network"}.issubset(ids))


if __name__ == "__main__":
    unittest.main()
