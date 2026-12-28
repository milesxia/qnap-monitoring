"""Service desktop: visible cards with live data, per-user layouts, and integration read access."""
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import auth as auth_api
from app.api import desktop as desktop_api
from app.api import display as display_api
from app.api import integrations as integrations_api
from app.api import navigation as navigation_api
from app.auth.login_guard import LoginGuard
from app.storage.app_db import AppDB
from app.storage.layout_db import MAX_LAYOUT_BYTES
from app.storage.navigation_db import NavigationStore

PASSWORDS = {"admin": "admin-pass-1234", "kid": "kid-pass-12345", "parent": "parent-pass-123"}
LAN = ("192.168.1.50", 50000)


class FakeIntegrations:
    """Just enough of the integration manager for the desktop endpoint."""

    def __init__(self):
        self.visible = []

    def catalog(self):
        return [{"id": "qbittorrent", "fields": [
            {"key": "state", "label": "连接状态", "value_type": "status", "unit": None},
            {"key": "download_speed", "label": "下载速度", "value_type": "number", "unit": "B/s"},
            {"key": "upload_speed", "label": "上传速度", "value_type": "number", "unit": "B/s"},
            {"key": "downloading_count", "label": "下载中", "value_type": "number", "unit": None},
            {"key": "torrents", "label": "任务列表", "value_type": "text", "unit": None},
        ]}]

    def list_instances(self):
        snapshot = {"state": "online", "last_success_at": 1700000000, "snapshot": {"data": {
            "state": "online", "download_speed": 1048576, "upload_speed": 0, "downloading_count": 3, "torrents": [{"x": 1}]}}}
        return [{"instance_id": "qb-1", "provider_id": "qbittorrent", "enabled": True, "snapshot_state": snapshot},
                {"instance_id": "qb-off", "provider_id": "qbittorrent", "enabled": False, "snapshot_state": snapshot}]

    def widget(self, instance, data):
        return None

    def mark_visible(self, instance_id, viewer_key, visible, ttl):
        self.visible.append((instance_id, viewer_key))
        return {"ok": True}

    def summary(self):
        return {"total": 1}


class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        path = Path(self.tmp.name) / "app.db"
        self.db = AppDB(path, "admin", "initial-pass-123")
        self.db.set_password(1, PASSWORDS["admin"], must_change=False)
        self.ids = {"admin": 1}
        for name, role in (("kid", "viewer"), ("parent", "operator")):
            user = self.db.create_user(name, PASSWORDS[name], role)
            self.db.set_password(user["id"], PASSWORDS[name], must_change=False)
            self.ids[name] = user["id"]
        app = FastAPI()
        app.state.app_db = self.db
        app.state.login_guard = LoginGuard()
        app.state.navigation_store = NavigationStore(path)
        app.state.config = SimpleNamespace(app_db=path)
        app.state.integration_manager = self.integrations = FakeIntegrations()
        for router in (auth_api.router, navigation_api.router, desktop_api.router, display_api.router, integrations_api.router):
            app.include_router(router)
        self.app = app
        self.path = path
        self.env = mock.patch.dict(os.environ, {"QNAP_TRUSTED_PROXIES": "none"})
        self.env.start()
        self.admin = self.signed_in("admin")
        group = self.admin.post("/api/navigation/groups", json={"name": "下载"}).json()["group"]
        self.downloader = self.card("qBittorrent", group["group_id"], allowed=[self.ids["parent"]], instance="qb-1")
        self.media = self.card("Jellyfin", group["group_id"])
        self.card("隐藏的卡片", group["group_id"], hidden=True)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def signed_in(self, name):
        client = TestClient(self.app, client=LAN)
        self.addCleanup(client.close)
        self.assertEqual(client.post("/api/auth/login", json={"username": name, "password": PASSWORDS[name]}).status_code, 200)
        return client

    def card(self, title, group_id, allowed=None, instance=None, hidden=False):
        settings = {}
        if allowed:
            settings["allowed_user_ids"] = allowed
        if instance:
            settings["integration_instance_id"] = instance
        response = self.admin.post("/api/navigation/cards", json={"title": title, "group_id": group_id, "hidden": hidden,
                                                                   "external_url": "https://example.com", "settings": settings})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["card"]

    def test_desktop_returns_visible_cards_and_only_their_live_data(self):
        parent = self.signed_in("parent").get("/api/desktop").json()
        self.assertEqual(sorted(card["title"] for card in parent["cards"]), ["Jellyfin", "qBittorrent"])
        live = parent["live"][self.downloader["card_id"]]
        self.assertEqual(live["state"], "online")
        self.assertEqual([field["key"] for field in live["fields"]], ["download_speed", "upload_speed", "downloading_count"])
        self.assertIn(("qb-1", f"user:{self.ids['parent']}"), self.integrations.visible)

        kid = self.signed_in("kid").get("/api/desktop").json()
        self.assertEqual([card["title"] for card in kid["cards"]], ["Jellyfin"])
        self.assertEqual(kid["live"], {})

    def test_viewers_can_no_longer_read_integration_data_directly(self):
        kid = self.signed_in("kid")
        for path in ("/api/integrations/instances", "/api/integrations/summary", "/api/integrations/catalog"):
            self.assertEqual(kid.get(path).status_code, 403, path)
        self.assertEqual(self.signed_in("parent").get("/api/integrations/summary").status_code, 200)

    def test_bad_integration_bindings_are_rejected_and_blank_ones_removed(self):
        bad = self.admin.post("/api/navigation/cards", json={"title": "x", "settings": {"integration_instance_id": "../etc"}})
        self.assertEqual(bad.status_code, 422)
        cleared = self.admin.patch(f"/api/navigation/cards/{self.media['card_id']}", json={"settings": {"integration_instance_id": ""}})
        self.assertNotIn("integration_instance_id", cleared.json()["card"]["settings"])

    def test_layouts_are_kept_per_user_device_and_mode(self):
        kid = self.signed_in("kid")
        layout = {"version": 1, "items": [{"id": self.media["card_id"], "size": "wide"}]}
        saved = kid.put("/api/layouts/desktop?device=mobile", json={"layout": layout}).json()
        self.assertEqual(kid.get("/api/layouts/desktop?device=mobile").json()["layout"], layout)
        self.assertIsNone(kid.get("/api/layouts/desktop?device=desktop").json()["layout"])
        self.assertIsNone(kid.get("/api/layouts/desktop?device=mobile&mode=display").json()["layout"])
        self.assertIsNone(self.admin.get("/api/layouts/desktop?device=mobile").json()["layout"])
        stale = kid.put("/api/layouts/desktop?device=mobile", json={"layout": layout, "expected_updated_at": saved["updated_at"] - 1})
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(kid.delete("/api/layouts/desktop?device=mobile").json(), {"deleted": True})

    def test_layout_keys_and_size_are_validated(self):
        for path in ("/api/layouts/elsewhere", "/api/layouts/desktop?device=tv", "/api/layouts/desktop?mode=x"):
            self.assertEqual(self.admin.get(path).status_code, 422, path)
        huge = {"items": [{"id": "x" * 100}] * (MAX_LAYOUT_BYTES // 100)}
        self.assertEqual(self.admin.put("/api/layouts/desktop", json={"layout": huge}).status_code, 413)
        self.assertEqual(self.admin.put("/api/layouts/desktop", json={"layout": {"items": "nope"}}).status_code, 422)

    def test_layouts_are_deleted_with_their_user(self):
        self.signed_in("kid").put("/api/layouts/desktop", json={"layout": {"items": []}})
        self.db.delete_user(self.ids["kid"])
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM dashboard_layouts").fetchone()[0], 0)

    def test_display_screens_read_the_bound_layout_but_cannot_change_it(self):
        self.signed_in("kid").put("/api/layouts/desktop?mode=display", json={"layout": {"items": [], "carousel_seconds": 20}})
        link = self.admin.post("/api/display-links", json={"name": "客厅", "user_id": self.ids["kid"]}).json()
        screen = TestClient(self.app, client=LAN)
        self.addCleanup(screen.close)
        screen.post("/api/display/claim", json={"token": link["token"]})
        self.assertEqual(screen.get("/api/layouts/desktop?mode=display").json()["layout"]["carousel_seconds"], 20)
        self.assertEqual(screen.put("/api/layouts/desktop?mode=display", json={"layout": {"items": []}}).status_code, 403)
        self.assertEqual([card["title"] for card in screen.get("/api/desktop").json()["cards"]], ["Jellyfin"])


    def test_cards_in_a_hidden_group_are_hidden_with_it(self):
        group_id = self.media["group_id"]
        self.admin.patch(f"/api/navigation/groups/{group_id}", json={"visibility": False})
        self.assertEqual(self.signed_in("parent").get("/api/desktop").json()["cards"], [])


if __name__ == "__main__":
    unittest.main()
