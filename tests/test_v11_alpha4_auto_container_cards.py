"""Automatic container cards for this NAS and remote nodes."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.services import protected_containers
from app.services.auto_container_cards import AutoContainerCards, parse_ps_ports, pick_port
from app.services.navigation_reconciliation import NavigationReconciliation
from app.storage.app_db import AppDB
from app.storage.navigation_db import NavigationStore, register_remote_nodes
from app.storage.navigation_discovery_db import NavigationDiscoveryStore
from app.storage.navigation_identity_db import NavigationIdentityStore


def container(cid, name, ports=(), state="running", labels=None):
    return {"id": cid * 64 if len(cid) == 1 else cid, "names": [name], "name": name, "image": f"{name}:latest", "state": state,
            "status": "Up", "labels": labels or {},
            "ports": [{"PrivatePort": private, "PublicPort": public, "Type": "tcp"} for public, private in ports]}


class FakeEngine:
    enabled = True

    def __init__(self, items):
        self.items = items

    def list_containers(self, limit=200):
        return {"items": list(self.items), "truncated": False, "limit": limit, "inventory_complete": True}


class FakeRemote:
    def __init__(self):
        self.nodes = [{"node_id": "node-ssh", "name": "Pi", "transport": "ssh", "host": "192.168.2.50", "enabled": True, "revoked_at": None}]
        self.items = [{"ID": "c" * 64, "Names": "homeassistant", "State": "running", "Ports": "0.0.0.0:8123->8123/tcp, :::8123->8123/tcp"},
                      {"ID": "d" * 64, "Names": "no-ports", "State": "running", "Ports": ""}]

    def list_nodes(self):
        return self.nodes

    def docker_containers(self, node_id):
        return {"node_id": node_id, "items": list(self.items)}


class AutoCardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        path = Path(self.tmp.name) / "app.db"
        self.db = AppDB(path, "admin", "initial-pass-123")
        self.navigation = NavigationStore(path)
        self.reconciliation = NavigationReconciliation(NavigationDiscoveryStore(path), self.navigation, NavigationIdentityStore(path))
        self.engine = FakeEngine([
            container("a", "jellyfin", [(8096, 8096), (8920, 8920)]),
            container("b", "redis"),
            container("e", "qnap-monitoring", [(3300, 3300)]),
        ])
        self.remote = FakeRemote()
        register_remote_nodes(lambda: {node["node_id"] for node in self.remote.nodes})
        self.env = mock.patch.dict(os.environ, {"NAS_IP": "192.168.2.210", "HOSTNAME": "", "QNAP_MANAGEMENT_CONTAINER_NAME": "qnap-monitoring"})
        self.env.start()
        self.service = AutoContainerCards(self.db, path, self.navigation, self.reconciliation,
                                          engine_getter=lambda: self.engine, remote_manager_getter=lambda: self.remote,
                                          protected_names_getter=lambda: protected_containers.names(self.db))

    def tearDown(self):
        register_remote_nodes(None)
        self.env.stop()
        self.tmp.cleanup()

    def cards(self):
        return {card["title"]: card for card in self.navigation.list_cards(True)}

    def test_port_helpers(self):
        self.assertEqual(pick_port([{"public_port": 18096, "private_port": 8096, "type": "tcp"}, {"public_port": 1900, "private_port": 1900, "type": "udp"}]), (18096, 8096))
        self.assertEqual(pick_port([{"public_port": 6379, "private_port": 6379, "type": "tcp"}, {"public_port": 9999, "private_port": 80, "type": "tcp"}]), (9999, 80))
        self.assertIsNone(pick_port([]))
        self.assertEqual(parse_ps_ports("0.0.0.0:8123->8123/tcp, :::8123->8123/tcp, 0.0.0.0:53->53/udp"),
                         [{"public_port": 8123, "private_port": 8123, "type": "tcp"}, {"public_port": 53, "private_port": 53, "type": "udp"}])

    def test_creates_cards_once_and_respects_the_user(self):
        result = self.service.scan()
        cards = self.cards()
        self.assertIn("Jellyfin", cards)
        self.assertNotIn("redis", cards, "no published port, no card")
        self.assertNotIn("qnap-monitoring", cards, "the panel itself is skipped")
        self.assertEqual(cards["Jellyfin"]["internal_url"], "http://192.168.2.210:8096")
        self.assertEqual(cards["Home Assistant"]["internal_url"], "http://192.168.2.50:8123")
        self.assertEqual(cards["Home Assistant"]["node_id"], "node-ssh")
        groups = {group["group_id"]: group["name"] for group in self.navigation.list_groups(True)}
        self.assertEqual(groups[cards["Jellyfin"]["group_id"]], "影音")
        self.assertEqual(cards["Jellyfin"]["icon_ref"], "builtin:jellyfin")
        self.assertEqual(groups[cards["Home Assistant"]["group_id"]], "Pi 容器")
        self.assertEqual(len(result["created"]), 2)

        self.navigation.update_card(cards["Jellyfin"]["card_id"], {"title": "影音"})
        again = self.service.scan()
        self.assertEqual(again["created"], [])
        self.assertIn("影音", self.cards(), "a scan never undoes the user's edit")

    def test_deleted_cards_stay_deleted(self):
        self.service.scan()
        cards = self.cards()
        self.navigation.delete_card(cards["Jellyfin"]["card_id"])
        self.navigation.delete_card(cards["Home Assistant"]["card_id"])
        result = self.service.scan()
        self.assertEqual(result["dismissed"], 2)
        self.assertEqual(self.service.scan()["created"], [])
        self.assertNotIn("Jellyfin", self.cards())
        self.assertNotIn("Home Assistant", self.cards())

    def test_removed_container_is_marked_and_restored(self):
        self.service.scan()
        jellyfin = self.engine.items[0]
        self.engine.items = self.engine.items[1:]
        self.remote.items = self.remote.items[1:]
        result = self.service.scan()
        self.assertEqual(result["removed"], 2)
        self.assertTrue(self.cards()["Jellyfin"]["settings"]["auto"]["removed"])
        self.assertTrue(self.cards()["Home Assistant"]["settings"]["auto"]["removed"])
        self.engine.items.insert(0, jellyfin)
        self.remote.items.insert(0, {"ID": "f" * 64, "Names": "homeassistant", "State": "running", "Ports": "0.0.0.0:8123->8123/tcp"})
        result = self.service.scan()
        self.assertEqual(result["restored"], 2)
        self.assertFalse(self.cards()["Jellyfin"]["settings"]["auto"]["removed"])
        self.assertEqual(self.cards()["Home Assistant"]["container_id"], "f" * 64, "re-created container keeps its card")

    def test_existing_card_with_the_same_address_is_linked(self):
        imported = self.navigation.create_card({"title": "Emby（导入）", "internal_url": "http://192.168.2.210:8096"})
        result = self.service.scan()
        self.assertEqual([item["name"] for item in result["linked"]], ["jellyfin"])
        cards = self.cards()
        self.assertNotIn("Jellyfin", cards)
        self.assertEqual(cards["Emby（导入）"]["settings"]["container"]["name"], "jellyfin")
        self.assertEqual(cards["Emby（导入）"]["card_id"], imported["card_id"])

    def test_disabled_and_protected(self):
        self.service.save_settings({"enabled": False})
        self.assertEqual(self.service.scan()["created"], [])
        self.service.save_settings({"enabled": True})
        self.service.scan()
        protected_containers.save(self.db, ["homeassistant", "jellyfin"])
        visible = protected_containers.filter_cards(self.navigation.list_cards(True), self.db, self.engine)
        self.assertEqual({card["title"] for card in visible} & {"Home Assistant", "Jellyfin"}, set())

    def test_settings_bounds(self):
        saved = self.service.save_settings({"scan_interval_seconds": 5, "group_name": "  "})
        self.assertEqual(saved["scan_interval_seconds"], 60)
        self.assertEqual(saved["group_name"], "容器")


if __name__ == "__main__":
    unittest.main()
