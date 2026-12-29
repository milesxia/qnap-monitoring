"""11.0.0-alpha.8: app catalog, containers sorted by purpose, history switch, new appearance settings."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.api.auth import DEFAULT_APPEARANCE, normalize_appearance_preferences
from app.services import app_catalog, history_policy
from app.services.auto_container_cards import AutoContainerCards
from app.services.navigation_reconciliation import NavigationReconciliation
from app.services.theme import normalize_scope
from app.storage.app_db import AppDB
from app.storage.metrics_db import MetricsDB
from app.storage.navigation_db import NavigationStore
from app.storage.navigation_discovery_db import NavigationDiscoveryStore
from app.storage.navigation_identity_db import NavigationIdentityStore


class CatalogTests(unittest.TestCase):
    def test_image_wins_over_the_container_name(self):
        self.assertEqual(app_catalog.match("media", "ghcr.io/jellyfin/jellyfin:10.9@sha256:ab")["app"], "jellyfin")
        self.assertEqual(app_catalog.match("my_qbittorrent_1", "some/fork:latest")["title"], "qBittorrent")
        self.assertEqual(app_catalog.match("npm", "jc21/nginx-proxy-manager:2")["title"], "Nginx Proxy Manager")
        self.assertEqual(app_catalog.match("web", "nginx:1.27")["title"], "Nginx")
        self.assertIsNone(app_catalog.match("my-own-thing", "me/private-thing:1"))
        self.assertIsNone(app_catalog.match("wavehalon", "me/x"), "a keyword inside another word does not count")

    def test_every_icon_exists_and_every_purpose_is_known(self):
        folder = Path(app_catalog.__file__).resolve().parents[1] / "assets" / "navigation-icons"
        icons = {item["id"] for item in json.loads((folder / "catalog.json").read_text(encoding="utf-8"))["icons"]}
        for key, title, purpose, icon in app_catalog._APPS:
            self.assertIn(purpose, app_catalog.PURPOSES, key)
            self.assertTrue(title)
            if icon:
                self.assertIn(icon, icons, key)
        keys = [entry[0] for entry in app_catalog._APPS]
        self.assertEqual(len(keys), len(set(keys)))

    def test_look(self):
        self.assertEqual(app_catalog.look({"icon_ref": "builtin:jellyfin"}), {"shape": "jellyfin", "color": "#00A4DC"})
        self.assertEqual(app_catalog.look({"title": "路由器", "settings": {}})["glyph"], "site")
        card = {"card_type": "container", "title": "AList", "settings": {"container": {"name": "alist"}}}
        self.assertEqual(app_catalog.look(card)["glyph"], "cloud")
        card = {"card_type": "container", "title": "x", "settings": {"container": {"name": "my-own-thing"}}}
        self.assertEqual(app_catalog.look(card)["glyph"], "container")


class Engine:
    enabled = True

    def __init__(self, items):
        self.items = items

    def list_containers(self, limit=200):
        return {"items": list(self.items), "count": len(self.items), "truncated": False, "inventory_complete": True, "limit": limit}


def container(letter, name, image, port, project=None):
    labels = {"com.docker.compose.project": project, "com.docker.compose.service": name} if project else {}
    return {"id": letter * 64, "names": [name], "image": image, "state": "running", "status": "Up", "labels": labels, "mounts": [], "networks": [],
            "ports": [{"PrivatePort": port, "PublicPort": port, "Type": "tcp"}], "identity_metadata_truncated": False}


class GroupingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        path = Path(self.tmp.name) / "app.db"
        self.db = AppDB(path, "admin", "initial-pass-123")
        self.navigation = NavigationStore(path)
        self.reconciliation = NavigationReconciliation(NavigationDiscoveryStore(path), self.navigation, NavigationIdentityStore(path))
        self.engine = Engine([
            container("a", "jellyfin", "jellyfin/jellyfin:latest", 8096, "media"),
            container("b", "qb", "linuxserver/qbittorrent:latest", 8080, "download"),
            container("c", "my-own-thing", "me/private:1", 9000, "lab"),
            container("d", "loner", "me/other:1", 9001),
        ])
        self.env = mock.patch.dict(os.environ, {"NAS_IP": "192.168.2.210", "HOSTNAME": "", "QNAP_MANAGEMENT_CONTAINER_NAME": "qnap-monitoring"})
        self.env.start()
        self.service = AutoContainerCards(self.db, path, self.navigation, self.reconciliation, engine_getter=lambda: self.engine)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def placed(self):
        groups = {group["group_id"]: group["name"] for group in self.navigation.list_groups(True)}
        return {card["title"]: groups.get(card["group_id"]) for card in self.navigation.list_cards(True)}

    def test_sorted_by_purpose_then_project(self):
        self.service.scan()
        self.assertEqual(self.placed(), {"Jellyfin": "影音", "qBittorrent": "下载", "my-own-thing": "lab", "loner": "其他"})
        names = [group["name"] for group in self.navigation.list_groups(True)]
        self.assertEqual(names, ["影音", "下载", "lab", "其他"])

    def test_changing_the_rule_moves_only_untouched_cards(self):
        self.service.scan()
        mine = self.navigation.create_group("我的", 0, True)
        jellyfin = next(card for card in self.navigation.list_cards(True) if card["title"] == "Jellyfin")
        self.navigation.update_card(jellyfin["card_id"], {"group_id": mine["group_id"]})
        self.service.save_settings({"group_mode": "project"})
        self.service.scan()
        self.assertEqual(self.placed(), {"Jellyfin": "我的", "qBittorrent": "download", "my-own-thing": "lab", "loner": "其他"})
        self.assertNotIn("影音", [group["name"] for group in self.navigation.list_groups(True)], "an emptied automatic group goes away")
        self.service.save_settings({"group_mode": "single", "group_name": "全部"})
        self.service.scan()
        self.assertEqual(self.placed(), {"Jellyfin": "我的", "qBittorrent": "全部", "my-own-thing": "全部", "loner": "全部"})
        self.assertIn("我的", [group["name"] for group in self.navigation.list_groups(True)])

    def test_cards_from_alpha_7_are_sorted_once(self):
        """alpha.7 put every card into one group, named after the container and without an icon."""
        self.service.scan()
        old = self.navigation.create_group("容器", 0, True)
        for card in self.navigation.list_cards(True):
            settings = dict(card["settings"])
            settings["auto"] = {"created_at": 1, "protected": False}
            self.navigation.update_card(card["card_id"], {"group_id": old["group_id"], "title": settings["container"]["name"], "icon_ref": None, "settings": settings})
        renamed = next(card for card in self.navigation.list_cards(True) if card["title"] == "qb")
        self.navigation.update_card(renamed["card_id"], {"title": "下载机"})
        result = self.service.scan()
        self.assertEqual(result["sorted"], 4)
        self.assertEqual(self.placed(), {"Jellyfin": "影音", "下载机": "下载", "my-own-thing": "lab", "loner": "其他"})
        self.assertEqual({card["title"]: card["icon_ref"] for card in self.navigation.list_cards(True)}["Jellyfin"], "builtin:jellyfin")
        self.assertNotIn("容器", [group["name"] for group in self.navigation.list_groups(True)])
        self.assertEqual(self.service.scan()["sorted"], 0)

    def test_two_of_the_same_app_keep_their_own_names(self):
        self.engine.items.append(container("e", "jellyfin-kids", "jellyfin/jellyfin:latest", 8097, "media"))
        self.service.scan()
        self.assertEqual({"Jellyfin", "jellyfin-kids"} & set(self.placed()), {"Jellyfin", "jellyfin-kids"})


class HistoryPolicyTests(unittest.TestCase):
    def test_on_by_default_even_after_lite(self):
        with tempfile.TemporaryDirectory() as folder:
            db = AppDB(Path(folder) / "app.db", "admin", "initial-pass-123")
            db.set_setting("mode", "lite")
            metrics = MetricsDB(Path(folder) / "metrics.db")
            self.assertTrue(history_policy.enabled(db))
            self.assertEqual(history_policy.retention_days(db), 30)
            self.assertEqual(history_policy.save(db, metrics, on=False, days=9999), {"recording": False, "retention_days": 365})
            self.assertFalse(history_policy.enabled(db))
            self.assertEqual(metrics.retention_days, 365)
            db.set_setting(history_policy.DAYS_KEY, "nonsense")
            self.assertEqual(history_policy.retention_days(db), 30)


class AppearanceTests(unittest.TestCase):
    def test_old_preferences_become_the_defaults(self):
        old = {"skin": "tech", "density": "compact", "homeSplit": "60", "dashboardTemplate": "p01", "homeDirection": "column", "homeSwap": True, "openMode": "viewer"}
        cleaned = normalize_appearance_preferences(old)
        self.assertEqual(cleaned, {**DEFAULT_APPEARANCE, "homeDirection": "column", "homeSwap": True, "phoneSwap": True, "openMode": "viewer"})

    def test_new_preferences_are_kept_and_bounded(self):
        cleaned = normalize_appearance_preferences({"design": "keys", "scheme": "dark", "motion": "off", "tileSize": "l", "homeSplit": 95.2, "phoneSplit": 5, "extra": 1})
        self.assertEqual(cleaned["phoneSplit"], 22)
        self.assertEqual((cleaned["design"], cleaned["scheme"], cleaned["motion"], cleaned["tileSize"], cleaned["homeSplit"]), ("keys", "dark", "off", "l", 70))
        self.assertNotIn("extra", cleaned)
        self.assertEqual(normalize_appearance_preferences({"design": "nope"})["design"], "glass")

    def test_drawn_wallpapers(self):
        self.assertEqual(normalize_scope({})["wallpaper"]["kind"], "scene")
        self.assertEqual(normalize_scope({"wallpaper": {"kind": "none"}})["wallpaper"]["kind"], "scene")
        self.assertEqual(normalize_scope({"wallpaper": {"kind": "scene", "scene": "night"}})["wallpaper"]["scene"], "night")
        self.assertEqual(normalize_scope({"wallpaper": {"kind": "scene", "scene": "../x"}})["wallpaper"]["scene"], "hills")


if __name__ == "__main__":
    unittest.main()
