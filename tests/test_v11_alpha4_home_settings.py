"""Home page title and slogan, and applying the appearance from a Docker-Panel backup."""
from __future__ import annotations

import base64
import json
import tempfile
import unittest
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import appearance as appearance_api
from app.api import auth as auth_api
from app.api import home_settings as home_api
from app.api import security_center as security_api
from app.auth.login_guard import LoginGuard
from app.services.security_center.runtime import SecurityCenter
from app.storage.app_db import AppDB
from app.storage.navigation_db import NavigationStore

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAYAAABytg0kAAAAEUlEQVR4nGP4z8DwH4QZYAwAR8oH+WdZbrcAAAAASUVORK5CYII=")


def backup():
    return {"app": "Docker-Panel", "version": "v2.3.5", "schemaVersion": 4, "exportedAt": "2026-12-14T00:00:00Z",
            "data": {"settings": {"pageTitle": "我的面板", "slogan": "TS-673a", "cardOpacity": 0.48, "cardRadius": 14,
                                  "iconShape": "circle", "showTime": True, "showSlogan": False, "showSearchBar": True,
                                  "navMode": "bottom", "defaultSearchEngine": "google",
                                  "titlePrefsJson": json.dumps({"showSeconds": True}),
                                  "searchEnginesJson": json.dumps([
                                      {"id": "baidu", "name": "百度", "url": "https://www.baidu.com/s?wd={query}"},
                                      {"id": "google", "name": "Google", "url": "https://www.google.com/search?q={query}"},
                                      {"id": "evil", "name": "Bad", "url": "javascript:alert({query})"}]),
                                  "backgroundUrl": "/uploads/backgrounds/desktop/d.jpg",
                                  "mobileBackgroundUrl": "/uploads/backgrounds/mobile/m.png"},
                     "groups": [{"id": "g1", "name": "常用", "layoutJson": "{}", "shortcuts": [
                         {"id": "c1", "name": "Emby", "internalUrl": "http://192.168.2.210:8096"}]}],
                     "integrations": [], "notifications": [], "nodes": [], "agentCredentials": [], "luckyIntegrations": []},
            "uploads": [{"path": "backgrounds/desktop/d.jpg", "contentBase64": base64.b64encode(JPEG).decode()},
                        {"path": "backgrounds/mobile/m.png", "contentBase64": base64.b64encode(PNG).decode()}]}


class HomeSettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)
        self.db = AppDB(self.data / "app.db", "lite", "admin", "initial-pass-123")
        self.db.set_password(1, "admin-pass-1234", must_change=False)
        viewer = self.db.create_user("kid", "viewer-pass-1234", "viewer")
        self.db.set_password(viewer["id"], "viewer-pass-1234", must_change=False)
        NavigationStore(self.data / "app.db")
        app = FastAPI()
        app.state.app_db = self.db
        center = SecurityCenter(self.data, self.data / "app.db")
        center.attach_imports()
        app.state.security_center = center
        app.state.login_guard = LoginGuard()
        for router in (auth_api.router, security_api.router, home_api.router, appearance_api.router):
            app.include_router(router)
        self.app = app
        self.admin = self.client("admin", "admin-pass-1234")
        self.viewer = self.client("kid", "viewer-pass-1234")

    def tearDown(self):
        self.tmp.cleanup()

    def client(self, name, password):
        client = TestClient(self.app)
        self.addCleanup(client.close)
        self.assertEqual(client.post("/api/auth/login", json={"username": name, "password": password}).status_code, 200)
        return client

    def test_title_and_slogan(self):
        self.assertEqual(self.viewer.put("/api/home/settings", json={"page_title": "x"}).status_code, 403)
        defaults = self.viewer.get("/api/home/settings").json()
        self.assertEqual(defaults["hero"], {"slogan": True, "time": True, "date": True, "seconds": False, "search": True})
        self.assertEqual([item["id"] for item in defaults["search_engines"]], ["bing", "baidu", "google"])
        self.assertEqual(defaults["default_engine"], "bing")
        self.assertFalse(defaults["group_bar"])
        saved = self.admin.put("/api/home/settings", json={"page_title": "  家里的 NAS\n", "slogan": "每天备份"}).json()
        self.assertEqual((saved["page_title"], saved["slogan"]), ("家里的 NAS", "每天备份"))
        seen = self.viewer.get("/api/home/settings").json()
        self.assertEqual(set(seen), {"page_title", "slogan", "hero", "search_engines", "default_engine", "group_bar"},
                         "viewers see only the public part")
        self.assertEqual(seen["page_title"], "家里的 NAS")

    def test_clock_search_and_group_bar(self):
        body = {"hero": {"seconds": True, "search": False}, "group_bar": True, "default_engine": "ddg",
                "search_engines": [{"name": "DuckDuckGo", "url": "https://duckduckgo.com/?q={query}"},
                                   {"id": "nas", "name": "站内", "url": "http://192.168.1.2:8080/search?q={query}"}]}
        saved = self.admin.put("/api/home/settings", json=body).json()
        self.assertEqual(saved["hero"], {"slogan": True, "time": True, "date": True, "seconds": True, "search": False})
        self.assertTrue(saved["group_bar"])
        self.assertEqual([item["id"] for item in saved["search_engines"]], ["duckduckgo-com", "nas"])
        self.assertEqual(saved["default_engine"], "duckduckgo-com", "an unknown default falls back to the first engine")
        for bad in ({"name": "X", "url": "https://example.com/search"}, {"name": "X", "url": "javascript:alert({query})"},
                    {"name": "X", "url": "ftp://example.com/{query}"}):
            response = self.admin.put("/api/home/settings", json={"search_engines": [bad]})
            self.assertEqual(response.status_code, 422, bad)
        self.assertEqual(self.viewer.put("/api/home/settings", json={"group_bar": False}).status_code, 403)

    def test_apply_docker_panel_appearance(self):
        self.assertEqual(self.admin.post("/api/home/settings/apply-docker-panel", json={}).status_code, 404)
        batch = self.admin.post("/api/security/imports/batches").json()
        self.admin.post(f"/api/security/imports/batches/{batch['batch_id']}/files", params={"filename": "dp.json"},
                        content=json.dumps(backup()).encode(), headers={"Content-Type": "application/octet-stream"})
        preview = self.admin.post(f"/api/security/imports/batches/{batch['batch_id']}/preview", json={"decisions": {}}).json()
        self.assertEqual(self.admin.post(f"/api/security/imports/previews/{preview['preview_id']}/commit",
                                         json={"preview_digest": preview["preview_digest"], "confirmation": preview["confirmation"]}).status_code, 200)
        info = self.admin.get("/api/home/settings").json()
        self.assertEqual(info["docker_panel_profile"]["source_version"], "v2.3.5")

        response = self.admin.post("/api/home/settings/apply-docker-panel", json={})
        self.assertEqual(response.status_code, 200, response.text)
        applied = response.json()["applied"]
        self.assertEqual(applied["page_title"], "我的面板")
        self.assertEqual(applied["card_opacity"], 48)
        self.assertIn("desktop_wallpaper", applied)
        self.assertIn("mobile_wallpaper", applied)
        theme = self.db.get_user_preferences(1)["preferences"]["theme"]["dashboard"]
        self.assertEqual(theme["wallpaper"], {**theme["wallpaper"], "kind": "image", "asset": applied["desktop_wallpaper"]})
        self.assertEqual(theme["opacity"], 48)
        self.assertEqual((theme["icon_shape"], theme["card_radius"]), ("circle", 14))
        self.assertEqual((theme["wallpaper"]["phone"], theme["wallpaper"]["phone_asset"]), ("image", applied["mobile_wallpaper"]))
        wallpapers = self.admin.get("/api/appearance/wallpapers").json()["items"]
        self.assertEqual(len(wallpapers), 2)
        stored = json.loads(self.db.get_setting("home_settings"))
        self.assertEqual(stored["imported"]["iconShape"], "circle")
        public = self.viewer.get("/api/home/settings").json()
        self.assertEqual(public["hero"], {"slogan": False, "time": True, "date": True, "seconds": True, "search": True})
        self.assertEqual([item["id"] for item in public["search_engines"]], ["baidu", "google"], "unsafe engines are dropped")
        self.assertEqual(public["default_engine"], "google")
        self.assertTrue(public["group_bar"])
        self.assertEqual(self.viewer.get("/api/home/settings").json()["page_title"], "我的面板")


if __name__ == "__main__":
    unittest.main()
