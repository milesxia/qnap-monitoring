"""Panels on the home page: every service's own interface, the switches, and who sees what."""
from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from app.api import desktop, integrations
from app.services import app_catalog, service_panels
from app.services.integration_engine import widgets
from app.services.integration_engine.catalog import PROVIDER_BY_ID
from app.services.integration_engine.http import IntegrationError
from app.services.integration_engine.manager import IntegrationManager
from app.services.integration_engine.panels import PANELS, ready
from app.storage.navigation_db import NavigationStore
from tests.fake_panels import KEY, PASSWORD, USER, Panels

ACCOUNT = {"username": USER, "password": PASSWORD}
# prefix, kind of service, what it is told, figures that must come out, a wrong key
CASES = [
    ("sonarr", "sonarr", {"api_key": KEY}, {"library": 3, "files": 72, "missing": 14, "downloads": 2, "size": 108_000_000_000}, {"api_key": "x"}),
    ("radarr", "radarr", {"api_key": KEY}, {"library": 2, "files": 1, "missing": 1, "downloads": 0}, {"api_key": "x"}),
    ("prowlarr", "prowlarr", {"api_key": KEY}, {"indexers": 2, "problems": 1, "queries": 960, "grabs": 33}, {"api_key": "x"}),
    ("jackett", "jackett", {"api_key": KEY}, {"indexers": 2, "private": 1, "public": 1}, {"api_key": "x"}),
    ("jellyseerr", "jellyseerr", {"api_key": KEY}, {"pending": 2, "processing": 5, "available": 34, "total": 41}, {"api_key": "x"}),
    ("navidrome", "navidrome", ACCOUNT, {"songs": 8421, "albums": 19, "artists": 2, "active_sessions": 1}, {**ACCOUNT, "password": "x"}),
    ("navidrome", "subsonic", ACCOUNT, {"songs": 8421}, {**ACCOUNT, "password": "x"}),
    ("audiobookshelf", "audiobookshelf", {"token": KEY}, {"books": 214, "podcasts": 6, "hours": 2140, "active_sessions": 1}, {"token": "x"}),
    ("plex", "plex", {"token": KEY}, {"libraries": 1, "active_sessions": 1, "transcoding": 1}, {"token": "x"}),
    ("aria2", "aria2", {"token": KEY}, {"down": 6_200_000, "downloading": 1, "done": 4}, {"token": "x"}),
    ("sab", "sabnzbd", {"api_key": KEY}, {"down": 5_242_880, "downloading": 1}, {"api_key": "x"}),
    ("nzbget", "nzbget", ACCOUNT, {"down": 5_000_000, "downloading": 1}, {**ACCOUNT, "password": "x"}),
    ("metube", "metube", {}, {"down": 4_200_000, "downloading": 1, "done": 1, "failed": 1}, None),
    ("ytdlp", "ytdlp_webui", {}, {"down": 2_100_000, "downloading": 1, "done": 1}, None),
    ("immich", "immich", {"api_key": KEY}, {"photos": 48210, "videos": 2210, "size": 512_000_000_000, "users": 2}, {"api_key": "x"}),
    ("openlist", "openlist", ACCOUNT, {"storages": 3, "problems": 1, "tasks": 1}, {**ACCOUNT, "password": "x"}),
    ("openlist", "openlist", {"token": KEY}, {"storages": 3}, {"token": "x"}),
    ("syncthing", "syncthing", {"api_key": KEY}, {"online": 1, "devices": 2, "left": 9_000_000_000}, {"api_key": "x"}),
    ("nextcloud", "nextcloud", ACCOUNT, {"files": 182_004, "users": 4, "active": 2, "shares": 27}, {**ACCOUNT, "password": "x"}),
    ("nextcloud", "nextcloud", {"token": KEY}, {"files": 182_004}, {"token": "x"}),
    ("paperless", "paperless_ngx", {"token": KEY}, {"documents": 1304, "inbox": 6}, {"token": "x"}),
    ("homeassistant", "home_assistant", {"token": KEY}, {"home": 1, "lights": 1, "switches": 1, "open": 1, "updates": 1}, {"token": "x"}),
    ("frigate", "frigate", {}, {"cameras": 2, "offline": 1, "inference": 11.4}, None),
    ("adguard", "adguard_home", ACCOUNT, {"queries": 58210, "blocked": 9320, "ratio": 16.0, "speed": 13.4}, {**ACCOUNT, "password": "x"}),
    ("pihole", "pihole", {"password": PASSWORD}, {"queries": 7497, "blocked": 3465, "ratio": 34.5, "clients": 10}, {"password": "x"}),
    ("pihole5", "pihole", {"password": PASSWORD}, {"queries": 1000, "blocked": 100, "ratio": 10}, {"password": "x"}),
    ("npm", "npm", ACCOUNT, {"hosts": 2, "off": 1, "streams": 2, "certificates": 2, "problems": 1}, {**ACCOUNT, "password": "x"}),
    ("traefik", "traefik", {}, {"routers": 14, "services": 12, "problems": 1}, None),
    ("lucky", "lucky", {"token": KEY}, {"rules": 1, "domains": 1, "off": 1}, {"token": "x"}),
    ("portainer", "portainer", {"api_key": KEY}, {"endpoints": 2, "running": 23, "stopped": 4}, {"api_key": "x"}),
    ("kuma", "uptime_kuma", {"api_key": KEY}, {"up": 1, "down_count": 1, "total": 2, "speed": 2}, {"api_key": "x"}),
    ("scrutiny", "scrutiny", {}, {"disks": 2, "problems": 1, "heat": 41}, None),
    ("gitea", "gitea", {"token": KEY}, {"repositories": 37, "unread": 3}, {"token": "x"}),
    ("n8n", "n8n", {"api_key": KEY}, {"workflows": 2, "active": 1, "failed": 1}, {"api_key": "x"}),
    ("qinglong", "qinglong", {"client_id": "a", "client_secret": PASSWORD}, {"jobs": 3, "running": 1, "off": 1}, {"client_id": "a", "client_secret": "x"}),
    ("ollama", "ollama", {}, {"models": 2, "running": 1, "video": 6_000_000_000}, None),
]


def instance(url, provider, credentials, **settings):
    return {"instance_id": None, "provider_id": provider, "name": provider, "base_url": url, "credentials": credentials, "settings": settings}


class ServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.panels = Panels()

    @classmethod
    def tearDownClass(cls):
        cls.panels.close()

    def read(self, prefix, provider, credentials, **settings):
        data = IntegrationManager.read(instance(f"{self.panels.url}/{prefix}", provider, credentials, **settings), strict=True)
        # What is stored is JSON without anything that looks like a key.
        from app.services.integration_engine.http import safe_json
        return widgets.build(provider, json.loads(json.dumps(safe_json(data))))

    def test_every_service_answers_with_its_figures(self):
        for prefix, provider, credentials, expected, _ in CASES:
            with self.subTest(prefix, provider=provider):
                card, _pictures = self.read(prefix, provider, credentials)
                figures = {item["key"]: item["value"] for item in card["stats"]}
                self.assertEqual({key: figures.get(key) for key in expected}, expected)
                self.assertTrue(all(item["label"] for item in card["stats"]))
                self.assertNotIn(KEY, json.dumps(card))
                self.assertNotIn(PASSWORD, json.dumps(card))

    def test_a_wrong_key_is_named_as_such(self):
        for prefix, provider, _, _, wrong in CASES:
            if wrong is None:
                continue
            with self.subTest(prefix, provider=provider), self.assertRaises(IntegrationError) as caught:
                self.read(prefix, provider, wrong)
            self.assertEqual(caught.exception.code, "authentication_failed", prefix)

    def test_a_wrong_address_is_no_panel(self):
        for prefix, provider, credentials, *_ in CASES:
            with self.subTest(prefix, provider=provider), self.assertRaises(IntegrationError):
                self.read("nothing", provider, credentials)

    def test_lists(self):
        sonarr, pictures = self.read("sonarr", "sonarr", {"api_key": KEY})
        self.assertEqual([(row["title"], row["subtitle"], row["percent"], row["eta"], row["paused"]) for row in sonarr["transfers"]],
                         [("第七码头", "S01E08", 65.0, 372, False), ("长夜电台", "S02E03", 0.0, 93600, True)])
        self.assertEqual(sonarr["posters"][0]["subtitle"], "S01E09")
        self.assertEqual(pictures[0], "path:/api/v3/mediacover/1/poster-250.jpg")
        self.assertEqual(self.read("radarr", "radarr", {"api_key": KEY})[0]["posters"][0]["title"], "北窗")
        self.assertEqual([row["subtitle"] for row in self.read("jellyseerr", "jellyseerr", {"api_key": KEY})[0]["posters"]], ["待审批", "已入库"])
        music = self.read("navidrome", "navidrome", ACCOUNT)[0]["sessions"]
        self.assertEqual([(row["title"], row["percent"], row["paused"]) for row in music], [("夜航", 38.1, False)], "something played an hour ago is not playing now")
        self.assertEqual([(row["title"], row["value"], row["tone"]) for row in self.read("openlist", "openlist", ACCOUNT)[0]["rows"]], [("/115", "异常", "bad"), ("/阿里云盘", "正常", "ok"), ("/本地", "已停用", "muted")])
        self.assertEqual([(row["title"], row["value"]) for row in self.read("kuma", "uptime_kuma", {"api_key": KEY})[0]["rows"]], [('Say "hi"', "离线"), ("路由器", 2)])
        self.assertEqual([(row["title"], row["value"], row["tone"]) for row in self.read("npm", "npm", ACCOUNT)[0]["rows"]], [("old.example.com", "配置出错", "bad"), ("nas.example.com", 12, "warn"), ("old.example.com", 70, "ok")])
        self.assertEqual(self.read("pihole", "pihole", {"password": PASSWORD})[0]["alert"], "保护已关闭")
        self.assertEqual(len(self.read("adguard", "adguard_home", ACCOUNT)[0]["spark"]["values"]), 24)
        self.assertEqual([(row["title"], row["value"]) for row in self.read("homeassistant", "home_assistant", {"token": KEY})[0]["rows"]], [("客厅温度", 22.4), ("卧室湿度", 48)])
        self.assertEqual([(row["title"], row["value"]) for row in self.read("homeassistant", "home_assistant", {"token": KEY}, entities="lock.front, sensor.bed_humidity")[0]["rows"]], [("大门", "已上锁"), ("卧室湿度", 48)])

    def test_pausing(self):
        from app.services.integration_engine.adapters import ADAPTERS
        for prefix, provider, credentials in (("aria2", "aria2", {"token": KEY}), ("sab", "sabnzbd", {"api_key": KEY})):
            about = instance(f"{self.panels.url}/{prefix}", provider, credentials)
            for action, paused in (("pause", True), ("resume", False)):
                row = self.read(prefix, provider, credentials)[0]["transfers"][0]
                ADAPTERS[provider].action(about, action, row["action"])
                self.assertEqual(self.read(prefix, provider, credentials)[0]["transfers"][0]["paused"], paused, provider)
            for bad in ({}, {"ids": ["../x"]}, {"ids": []}):
                with self.assertRaises(IntegrationError):
                    ADAPTERS[provider].action(about, "pause", bad)

    def test_pictures_come_from_the_service_itself(self):
        for prefix, provider, credentials in (("sonarr", "sonarr", {"api_key": KEY}), ("navidrome", "navidrome", ACCOUNT), ("audiobookshelf", "audiobookshelf", {"token": KEY}), ("plex", "plex", {"token": KEY})):
            _, pictures = self.read(prefix, provider, credentials)
            kind, body = widgets.Pictures._fetch(instance(f"{self.panels.url}/{prefix}", provider, credentials), next(item for item in pictures if item))
            self.assertEqual((kind, body[:4]), ("image/png", b"\x89PNG"), provider)

    def test_one_sign_in_serves_many_readings(self):
        with tempfile.TemporaryDirectory() as folder:
            manager = IntegrationManager(folder)
            made = asyncio.run(manager.connect({"provider_id": "openlist", "base_url": f"{self.panels.url}/openlist", "credentials": ACCOUNT}))
            self.panels.requests.clear()
            for _ in range(3):
                asyncio.run(manager.refresh(made["instance_id"]))
            self.assertLessEqual(self.panels.requests.count(("openlist", "/api/auth/login")), 1)


class OddAnswerTests(unittest.TestCase):
    """Services change between versions. A strange answer to one question may cost its figure, never the page,
    and is reported in words."""

    def test_every_answer_may_be_strange(self):
        with Panels() as panels:
            lost = []
            for prefix, provider, credentials, expected, _ in CASES:
                paths = [path for service, path in panels.table if service == prefix]
                for path in paths:
                    for odd in (None, [], {}, "text", 7, {"data": None}, [None, 1, "x"]):
                        with self.subTest(prefix, path=path, odd=odd):
                            normal = panels.table[(prefix, path)]
                            panels.table[(prefix, path)] = lambda q, b, h, odd=odd: odd
                            try:
                                data = IntegrationManager.read(instance(f"{panels.url}/{prefix}", provider, credentials), strict=True)
                                widgets.build(provider, json.loads(json.dumps(data)))
                            except IntegrationError as exc:
                                if exc.code == "unexpected_answer":
                                    lost.append((prefix, path, odd))
                            finally:
                                panels.table[(prefix, path)] = normal
            # Only the one answer a panel is built on may cost the panel; everything beside it is left out quietly.
            beside = {"/api/v3/queue", "/api/v3/health", "/api/v1/indexerstatus", "/api/v1/request", "/api/users/online", "/api/server/storage", "/rest/db/status", "/api/events",
                      "/api/history", "/api/stats/top_domains", "/api/dns/blocking", "/api/nginx/certificates", "/api/reports/hosts", "/api/http/routers", "/api/system/status",
                      "/api/v1/notifications/new", "/api/v1/executions", "/api/ps", "/api/v1/version"}
            self.assertEqual([], [item for item in lost if item[1] in beside])


class CatalogueTests(unittest.TestCase):
    def test_every_panel_is_described(self):
        for provider, spec in PANELS.items():
            self.assertIn(provider, PROVIDER_BY_ID)
            fields = set(PROVIDER_BY_ID[provider].auth_fields)
            self.assertLessEqual(set(spec.required) | {name for names in spec.any_of for name in names}, fields, provider)
            self.assertTrue(spec.help and app_catalog.match(spec.app), provider)
        self.assertEqual(set(app_catalog.PROVIDERS.values()), set(PANELS))

    def test_ready(self):
        self.assertTrue(ready("metube", {}) and ready("openlist", {"token": "x"}) and ready("openlist", ACCOUNT))
        self.assertFalse(ready("emby", {"api_key": " "}) or ready("openlist", {"username": "a"}))


class SwitchTests(unittest.TestCase):
    """The page in 设置 → 集成, with a real store, real cards and services that answer over HTTP."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.panels = Panels()
        self.manager = IntegrationManager(self.folder.name)
        self.navigation = NavigationStore(Path(self.folder.name) / "app.db")
        self.navigation.initialize()
        port = int(self.panels.url.rpartition(":")[2])
        containers = [{"id": "1", "names": ["embyserver"], "image": "amilys/embyserver:beta", "state": "running", "ports": [{"PrivatePort": 8920, "PublicPort": 8920, "Type": "tcp"}, {"PrivatePort": 8096, "PublicPort": 8098, "Type": "tcp"}]},
                      {"id": "2", "names": ["metube"], "image": "ghcr.io/alexta69/metube", "state": "running", "ports": [{"PrivatePort": 8081, "PublicPort": port, "Type": "tcp"}]},
                      {"id": "3", "names": ["web"], "image": "nginx", "state": "running", "ports": []}]
        engine = SimpleNamespace(list_containers=lambda limit: {"items": containers})
        self.audit = mock.Mock()
        self.request = SimpleNamespace(url=SimpleNamespace(hostname="192.168.2.210"), app=SimpleNamespace(state=SimpleNamespace(
            integration_manager=self.manager, docker_engine=engine, navigation_store=self.navigation, app_db=SimpleNamespace(audit=self.audit, path=Path(self.folder.name) / "app.db"), auto_container_cards=None)))
        self.user = {"id": 1, "username": "admin", "role": "admin"}

    def tearDown(self):
        self.panels.close()
        self.folder.cleanup()

    def listed(self):
        return integrations.list_panels(self.request, self.user)

    def test_running_services_come_first_with_an_address(self):
        found = self.listed()
        self.assertEqual([(row["provider_id"], row["container"], row["url"], row["enabled"]) for row in found["items"]],
                         [("emby", "embyserver", "http://192.168.2.210:8098", False), ("metube", "metube", f"http://192.168.2.210:{self.panels.url.rpartition(':')[2]}", False)])
        self.assertEqual(len(found["items"]) + len(found["others"]), len(PANELS))
        self.assertEqual([field["key"] for field in found["items"][0]["fields"]], ["api_key"])

    def test_on_off_and_on_again(self):
        body = integrations.PanelInput(provider_id="sonarr", base_url=f"{self.panels.url}/sonarr", credentials={"api_key": KEY})
        made = asyncio.run(integrations.connect_panel(body, self.request, self.user))
        cards = self.navigation.list_cards(True)
        self.assertEqual([(card["title"], card["hidden"]) for card in cards], [("Sonarr", False)], "a service without a container gets a tile")
        self.assertEqual(self.navigation.list_groups(True)[0]["name"], "影音")
        live = desktop._live(self.request, cards, self.user)
        self.assertEqual(live[cards[0]["card_id"]]["widget"]["kind"], "service")
        off = asyncio.run(integrations.switch_panel(made["instance_id"], integrations.SwitchInput(enabled=False), self.request, self.user))
        self.assertEqual((off["enabled"], [card["hidden"] for card in self.navigation.list_cards(True)]), (False, [True]))
        self.assertEqual(self.manager.store.get_runtime_instance(made["instance_id"])["credentials"], {"api_key": KEY}, "off keeps the key")
        row = next(item for item in self.listed()["items"] if item["provider_id"] == "sonarr")
        self.assertEqual((row["enabled"], row["known_fields"]), (False, ["api_key"]))
        self.assertNotIn(KEY, json.dumps(self.listed()))
        again = asyncio.run(integrations.switch_panel(made["instance_id"], integrations.SwitchInput(enabled=True), self.request, self.user))
        self.assertEqual((again["error"], [card["card_id"] for card in self.navigation.list_cards(False)]), (None, [cards[0]["card_id"]]), "the same tile, in its old place")
        integrations.delete_instance(made["instance_id"], self.request, self.user)
        self.assertEqual(self.navigation.list_cards(True), [])

    def test_nothing_is_stored_when_the_service_does_not_answer(self):
        for credentials, address, code in (({"api_key": "wrong"}, "/sonarr", "authentication_failed"), ({}, "/sonarr", "credentials_required"), ({"api_key": KEY}, "/nothing", "upstream_not_found")):
            body = integrations.PanelInput(provider_id="sonarr", base_url=self.panels.url + address, credentials=credentials)
            with self.assertRaises(integrations.HTTPException) as caught:
                asyncio.run(integrations.connect_panel(body, self.request, self.user))
            self.assertEqual(caught.exception.detail["code"], code)
        self.assertEqual(self.manager.list_instances(), [])
        self.assertEqual(self.navigation.list_cards(True), [])

    def test_changing_keeps_the_fields_left_empty(self):
        made = asyncio.run(integrations.connect_panel(integrations.PanelInput(provider_id="nzbget", base_url=f"{self.panels.url}/nzbget", credentials=ACCOUNT), self.request, self.user))
        asyncio.run(integrations.change_panel(made["instance_id"], integrations.PanelInput(base_url=f"{self.panels.url}/nzbget", credentials={"username": USER, "password": ""}), self.request, self.user))
        self.assertEqual(self.manager.store.get_runtime_instance(made["instance_id"])["credentials"], ACCOUNT)
        with self.assertRaises(integrations.HTTPException):
            asyncio.run(integrations.change_panel(made["instance_id"], integrations.PanelInput(credentials={"password": "wrong"}), self.request, self.user))
        self.assertEqual(self.manager.store.get_runtime_instance(made["instance_id"])["credentials"], ACCOUNT, "a failed change changes nothing")

    def test_a_container_keeps_its_own_tile(self):
        card = self.navigation.create_card({"card_type": "custom", "title": "MeTube", "internal_url": "http://192.168.2.210:8081", "settings": {"container": {"node_id": "local", "name": "metube"}, "auto": {"image": "ghcr.io/alexta69/metube"}}})
        asyncio.run(integrations.connect_panel(integrations.PanelInput(provider_id="metube", base_url=f"{self.panels.url}/metube", container="metube"), self.request, self.user))
        self.assertEqual([item["card_id"] for item in self.navigation.list_cards(True)], [card["card_id"]])
        self.assertIn(card["card_id"], desktop._live(self.request, self.navigation.list_cards(False), self.user))

    def test_guests_get_figures_but_no_names(self):
        asyncio.run(integrations.connect_panel(integrations.PanelInput(provider_id="immich", base_url=f"{self.panels.url}/immich", credentials={"api_key": KEY}), self.request, self.user))
        cards = self.navigation.list_cards(False)
        own = desktop._live(self.request, cards, self.user)[cards[0]["card_id"]]["widget"]
        guest = desktop._live(self.request, cards, {"id": 2, "role": "viewer"})[cards[0]["card_id"]]["widget"]
        self.assertEqual([row["title"] for row in own["rows"]], ["爸爸", "妈妈"])
        self.assertEqual((guest["rows"], guest["stats"]), ([], own["stats"]))

    def test_old_connections_without_a_key_go_on(self):
        """Lucky, Nginx Proxy Manager and others only checked the address before."""
        self.manager.store.create_instance("lucky", "Lucky", f"{self.panels.url}/ollama/api/version", {}, {}, True, 60, False, instance_id="old")
        result = asyncio.run(self.manager.refresh("old"))
        self.assertEqual(result["snapshot"]["state"], "online")

    def test_two_accounts_find_their_own_container(self):
        cards = [{"card_id": "a", "card_type": "container", "title": "emby", "internal_url": "http://nas:8096", "settings": {"container": {"name": "emby"}, "auto": {"image": "emby/embyserver"}}},
                 {"card_id": "b", "card_type": "container", "title": "emby2", "internal_url": "http://nas:8097", "settings": {"container": {"name": "emby2"}, "auto": {"image": "emby/embyserver"}}}]
        accounts = {"x": {"provider_id": "emby", "enabled": True, "base_url": "http://nas:8097"}, "y": {"provider_id": "emby", "enabled": True, "base_url": "http://other:1", "settings": {"container": "emby"}}}
        self.assertEqual(service_panels.links(cards, accounts), {"a": "y", "b": "x"})


if __name__ == "__main__":
    unittest.main()
