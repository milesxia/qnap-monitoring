"""Navigation imports from Homepage, Dashy, Homarr, Heimdall and Flame."""
from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import auth as auth_api
from app.api import security_center as security_api
from app.services.security_center.parsers import parse_upload
from app.services.security_center.runtime import SecurityCenter
from app.storage.app_db import AppDB
from app.storage.navigation_db import NavigationStore

HOMEPAGE_SERVICES = b"""
- Media:
    - Jellyfin:
        href: http://192.168.1.10:8096
        description: Movies and shows
        icon: jellyfin.png
        widget:
          type: jellyfin
          url: http://192.168.1.10:8096
          key: super-secret-api-key
    - Overseerr:
        href: https://requests.example.com/?token=abc123
        icon: mdi-movie
- Downloads:
    - Torrents:
        - qBittorrent:
            href: http://nas.local:8080
            icon: si-qbittorrent
"""

HOMEPAGE_BOOKMARKS = b"""
- Developer:
    - Github:
        - abbr: GH
          href: https://github.com/
"""

DASHY = b"""
pageInfo:
  title: Home Lab
sections:
  - name: Tools
    items:
      - title: Portainer
        url: http://192.168.1.10:9000
        icon: hl-portainer
        description: Containers
      - title: Bad link
        url: javascript:alert(1)
      - title: Group
        subItems:
          - title: Grafana
            url: https://grafana.example.com
    widgets:
      - type: weather
        options: {apiKey: secret}
pages:
  - name: Other
    path: other.yml
"""

HOMARR = {
    "schemaVersion": 2,
    "configProperties": {"name": "default"},
    "categories": [{"id": "cat-1", "position": 1, "name": "Media"}],
    "wrappers": [{"id": "default", "position": 0}],
    "apps": [
        {"id": "a1", "name": "Plex", "url": "http://192.168.1.20:32400", "behaviour": {"externalUrl": "https://plex.example.com", "isOpeningNewTab": True},
         "appearance": {"iconUrl": "https://cdn.jsdelivr.net/gh/walkxcode/dashboard-icons/png/plex.png"},
         "area": {"type": "category", "properties": {"id": "cat-1"}},
         "integration": {"type": "plex", "properties": [{"field": "apiKey", "type": "private", "value": "secret-token"}]}},
        {"id": "a2", "name": "Router", "url": "http://192.168.1.1", "behaviour": {}, "appearance": {"iconUrl": "/icons/router.png"},
         "area": {"type": "wrapper", "properties": {"id": "default"}}},
    ],
    "widgets": [{"id": "w1", "type": "weather"}],
}

HEIMDALL_EXPORT = [
    {"title": "Sonarr", "colour": "#222", "url": "http://192.168.1.10:8989", "description": "", "appid": "abc", "appdescription": "TV", "tags": ["Media", "Arr"]},
    {"title": "Home Assistant", "colour": "#111", "url": "https://ha.example.com", "appid": None, "tags": []},
]


def make_sqlite(path: Path, statements: list[str]) -> bytes:
    conn = sqlite3.connect(path)
    for statement in statements:
        conn.execute(statement)
    conn.commit()
    conn.close()
    return path.read_bytes()


class DashboardParserTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def document(self, name, raw):
        parsed = parse_upload(name, raw)
        self.assertTrue(parsed["supported"], parsed.get("unsupported_reason"))
        return parsed, parsed["documents"][0]

    @staticmethod
    def cards_by_title(document):
        return {card["title"]: card for card in document["cards"]}

    def group_name(self, document, card):
        return next(group["name"] for group in document["groups"] if group["source_id"] == card["group_source_id"])

    def test_homepage_services_with_nested_groups_icons_and_no_secrets(self):
        parsed, doc = self.document("services.yaml", HOMEPAGE_SERVICES)
        self.assertEqual(parsed["format"], "homepage.services")
        cards = self.cards_by_title(doc)
        self.assertEqual(set(cards), {"Jellyfin", "Overseerr", "qBittorrent"})
        self.assertEqual(cards["Jellyfin"]["internal_url"], "http://192.168.1.10:8096/")
        self.assertEqual(cards["Jellyfin"]["external_url"], "")
        self.assertEqual(cards["Jellyfin"]["icon_ref"], "builtin:jellyfin")
        self.assertEqual(cards["qBittorrent"]["icon_ref"], "builtin:qbittorrent")
        self.assertEqual(cards["qBittorrent"]["internal_url"], "http://nas.local:8080/")
        self.assertEqual(self.group_name(doc, cards["qBittorrent"]), "Downloads / Torrents")
        self.assertEqual((cards["Overseerr"]["internal_url"], cards["Overseerr"]["external_url"]), ("", ""), "token URLs are dropped")
        codes = {warning["code"] for warning in parsed["warnings"]}
        self.assertTrue({"homepage.widgets_skipped", "import.url_secret_removed"} <= codes)
        self.assertNotIn("super-secret-api-key", json.dumps(parsed))
        self.assertNotIn("abc123", json.dumps(parsed))

    def test_homepage_bookmarks(self):
        parsed, doc = self.document("bookmarks.yaml", HOMEPAGE_BOOKMARKS)
        self.assertEqual(parsed["format"], "homepage.bookmarks")
        card = self.cards_by_title(doc)["Github"]
        self.assertEqual((card["external_url"], card["source_metadata"]["abbr"]), ("https://github.com/", "GH"))

    def test_dashy_sections_subitems_and_bad_links(self):
        parsed, doc = self.document("conf.yml", DASHY)
        self.assertEqual(parsed["format"], "dashy.conf")
        cards = self.cards_by_title(doc)
        self.assertEqual(set(cards), {"Portainer", "Bad link", "Grafana"}, "a group item without its own link is not a card")
        self.assertEqual(cards["Portainer"]["icon_ref"], "builtin:portainer")
        self.assertEqual(cards["Bad link"]["external_url"], "")
        codes = {warning["code"] for warning in parsed["warnings"]}
        self.assertTrue({"dashy.widgets_skipped", "dashy.subitems_flattened", "dashy.pages_not_followed", "import.url_skipped"} <= codes)
        self.assertNotIn('"secret"', json.dumps(parsed))

    def test_homarr_legacy_export(self):
        parsed, doc = self.document("default.json", json.dumps(HOMARR).encode())
        self.assertEqual(parsed["format"], "homarr.legacy")
        cards = self.cards_by_title(doc)
        self.assertEqual(cards["Plex"]["internal_url"], "http://192.168.1.20:32400/")
        self.assertEqual(cards["Plex"]["external_url"], "https://plex.example.com/")
        self.assertEqual(cards["Plex"]["icon_ref"], "builtin:plex", "CDN icons of known services use the built-in copy")
        self.assertEqual(self.group_name(doc, cards["Plex"]), "Media")
        self.assertEqual(self.group_name(doc, cards["Router"]), "应用")
        self.assertIn("homarr.integrations_skipped", {warning["code"] for warning in parsed["warnings"]})
        self.assertNotIn("secret-token", json.dumps(parsed))

    def test_heimdall_item_export(self):
        parsed, doc = self.document("heimdall-export.json", json.dumps(HEIMDALL_EXPORT).encode())
        self.assertEqual(parsed["format"], "heimdall.items")
        cards = self.cards_by_title(doc)
        self.assertEqual(self.group_name(doc, cards["Sonarr"]), "Media")
        self.assertEqual(self.group_name(doc, cards["Home Assistant"]), "Heimdall")
        self.assertEqual(cards["Home Assistant"]["icon_ref"], "builtin:home-assistant", "matched by title")

    def test_heimdall_database(self):
        raw = make_sqlite(self.folder / "app.sqlite", [
            'CREATE TABLE items (id INTEGER PRIMARY KEY, title TEXT, colour TEXT, icon TEXT, url TEXT, description TEXT, pinned INT, "order" INT, deleted_at TEXT, type INT, appid TEXT)',
            "CREATE TABLE item_tag (item_id INT, tag_id INT)",
            "INSERT INTO items VALUES (1,'Media','#000',NULL,NULL,NULL,1,0,NULL,1,NULL)",
            "INSERT INTO items VALUES (2,'Radarr','#333','icons/radarr.png','http://192.168.1.10:7878','Movies',1,2,NULL,0,NULL)",
            "INSERT INTO items VALUES (3,'Gone','#333',NULL,'http://x.example.com',NULL,1,1,'2024-01-01',0,NULL)",
            "INSERT INTO items VALUES (4,'Wiki','#333',NULL,'https://wiki.example.com',NULL,1,1,NULL,0,NULL)",
            "INSERT INTO item_tag VALUES (2,1), (4,0)",
        ])
        parsed, doc = self.document("app.sqlite", raw)
        self.assertEqual(parsed["format"], "heimdall.db")
        cards = self.cards_by_title(doc)
        self.assertEqual(set(cards), {"Radarr", "Wiki"}, "tags and deleted items are not cards")
        self.assertEqual(self.group_name(doc, cards["Radarr"]), "Media")
        self.assertEqual(cards["Radarr"]["icon_ref"], "builtin:radarr")
        self.assertEqual([card["title"] for card in doc["cards"] if self.group_name(doc, card) == "Heimdall"], ["Wiki"])

    def test_flame_database(self):
        raw = make_sqlite(self.folder / "db.sqlite", [
            "CREATE TABLE apps (id INTEGER PRIMARY KEY, name TEXT, url TEXT, icon TEXT, isPinned INT, orderId INT, isPublic INT, description TEXT)",
            "CREATE TABLE categories (id INTEGER PRIMARY KEY, name TEXT, isPinned INT, orderId INT, isPublic INT)",
            "CREATE TABLE bookmarks (id INTEGER PRIMARY KEY, name TEXT, url TEXT, categoryId INT, icon TEXT, orderId INT, isPublic INT)",
            "INSERT INTO apps VALUES (1,'Docker','http://192.168.1.10:9000','docker',1,0,1,'containers')",
            "INSERT INTO categories VALUES (1,'Reading',1,0,1)",
            "INSERT INTO bookmarks VALUES (1,'Hacker News','https://news.ycombinator.com',1,'',0,1), (2,'Loose','https://example.org',99,'',1,1)",
        ])
        parsed, doc = self.document("db.sqlite", raw)
        self.assertEqual(parsed["format"], "flame.db")
        cards = self.cards_by_title(doc)
        self.assertEqual(cards["Docker"]["icon_ref"], "builtin:docker")
        self.assertEqual(self.group_name(doc, cards["Docker"]), "应用")
        self.assertEqual(self.group_name(doc, cards["Hacker News"]), "Reading")
        self.assertEqual(self.group_name(doc, cards["Loose"]), "书签")

    def test_hostile_and_unknown_inputs(self):
        bomb = b"a: &a [x, x, x, x, x, x, x, x, x]\n" + b"".join(
            f"{chr(98 + i)}: &{chr(98 + i)} [*{chr(97 + i)}, *{chr(97 + i)}, *{chr(97 + i)}, *{chr(97 + i)}, *{chr(97 + i)}, *{chr(97 + i)}, *{chr(97 + i)}, *{chr(97 + i)}, *{chr(97 + i)}]\n".encode()
            for i in range(8))
        self.assertFalse(parse_upload("bomb.yaml", bomb)["supported"])
        sections = b"sections:\n  - &s {name: Loop, items: [{title: A, url: 'https://a.example.com'}]}\n" + b"  - *s\n" * 3
        self.assertTrue(parse_upload("conf.yml", sections)["supported"], "ordinary aliases still work")
        self.assertFalse(parse_upload("x.yaml", b"!!python/object/apply:os.system ['id']")["supported"])
        self.assertFalse(parse_upload("notes.txt", b"just some text")["supported"])
        self.assertIn("Homepage", parse_upload("random.json", b'{"hello": 1}')["unsupported_reason"])
        view = make_sqlite(self.folder / "view.sqlite", [
            "CREATE TABLE categories (id INTEGER PRIMARY KEY, name TEXT)",
            "CREATE VIEW apps AS SELECT 1 AS id, 'Evil' AS name, 'https://evil.example.com' AS url",
        ])
        self.assertFalse(parse_upload("view.sqlite", view)["supported"], "views are never read as tables")
        other = make_sqlite(self.folder / "other.sqlite", ["CREATE TABLE notes (id INTEGER)"])
        self.assertIn("不是 Flame 或 Heimdall", parse_upload("other.sqlite", other)["unsupported_reason"])
        broken = bytearray(make_sqlite(self.folder / "broken.sqlite", ["CREATE TABLE items (id INTEGER)", "CREATE TABLE item_tag (a INT)"]))
        broken[100:4096] = b"\xff" * (4096 - 100)
        self.assertFalse(parse_upload("broken.sqlite", bytes(broken))["supported"])


class DashboardImportFlowTests(unittest.TestCase):
    """Upload, preview and commit through the HTTP API, as the admin page does."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)
        self.db = AppDB(self.data / "app.db", "lite", "admin", "initial-pass-123")
        self.db.set_password(1, "admin-pass-1234", must_change=False)
        self.navigation = NavigationStore(self.data / "app.db")
        app = FastAPI()
        app.state.app_db = self.db
        center = SecurityCenter(self.data, self.data / "app.db")
        center.attach_imports()  # the app does this once navigation storage exists
        app.state.security_center = center
        from app.auth.login_guard import LoginGuard
        app.state.login_guard = LoginGuard()
        app.include_router(auth_api.router)
        app.include_router(security_api.router)
        self.client = TestClient(app)
        self.assertEqual(self.client.post("/api/auth/login", json={"username": "admin", "password": "admin-pass-1234"}).status_code, 200)

    def tearDown(self):
        self.client.close()
        self.tmp.cleanup()

    def test_homepage_file_becomes_navigation_cards(self):
        batch = self.client.post("/api/security/imports/batches").json()
        uploaded = self.client.post(f"/api/security/imports/batches/{batch['batch_id']}/files", params={"filename": "services.yaml"},
                                    content=HOMEPAGE_SERVICES, headers={"Content-Type": "application/octet-stream"})
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        self.assertEqual((uploaded.json()["format"], uploaded.json()["supported"]), ("homepage.services", True))
        preview = self.client.post(f"/api/security/imports/batches/{batch['batch_id']}/preview", json={"decisions": {}})
        self.assertEqual(preview.status_code, 200, preview.text)
        body = preview.json()
        self.assertTrue(body["ready"])
        self.assertEqual(body["summary"]["new"], 3)
        committed = self.client.post(f"/api/security/imports/previews/{body['preview_id']}/commit",
                                     json={"preview_digest": body["preview_digest"], "confirmation": body["confirmation"]})
        self.assertEqual(committed.status_code, 200, committed.text)
        titles = {card["title"] for card in self.navigation.list_cards(True)}
        self.assertTrue({"Jellyfin", "Overseerr", "qBittorrent"} <= titles)
        groups = {group["name"] for group in self.navigation.list_groups(True)}
        self.assertTrue({"Media", "Downloads / Torrents"} <= groups)


if __name__ == "__main__":
    unittest.main()


class ImportScreenWiringTests(unittest.TestCase):
    def test_navigation_page_offers_the_import_drawer_to_admins(self):
        src = Path(__file__).resolve().parents[1] / "frontend" / "src" / "admin"
        page = (src / "pages" / "NavigationPage.vue").read_text(encoding="utf-8")
        drawer = (src / "components" / "ImportDrawer.vue").read_text(encoding="utf-8")
        self.assertIn('<ImportDrawer v-if="importing"', page)
        self.assertIn('@click="importing = true">导入</button>', page.split('v-if="isAdmin && tab === \'cards\'"')[1].split("</template>")[0])
        self.assertIn('accept=".json,.yaml,.yml,.sqlite,.db,.zip"', drawer)
        for source in ("Sun-Panel", "Docker-Panel", "Homepage", "Dashy", "Homarr", "Heimdall", "Flame"):
            self.assertIn(f"['{source}'", drawer)
        self.assertIn("confirmation: preview.value.confirmation", drawer)
