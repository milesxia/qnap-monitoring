"""Stopped containers on the home page, and starting and stopping from there."""
from __future__ import annotations

import os
import unittest
from types import SimpleNamespace
from unittest import mock

from app.api import desktop, docker
from app.services import protected_containers
from app.services.container_status import ContainerStatus
from app.services.docker_engine import DockerEngineClient
from tests import test_v11_alpha4_auto_container_cards as earlier

container = earlier.container


def inspected(ports=None, network="bridge", exposed=()):
    return {"Id": "x", "HostConfig": {"NetworkMode": network, "PortBindings": {f"{private}/tcp": [{"HostIp": "", "HostPort": str(public)}] for public, private in ports or ()}},
            "Config": {"ExposedPorts": {f"{port}/tcp": {} for port in exposed}}}


class DeclaredPortTests(unittest.TestCase):
    def ports(self, document):
        engine = DockerEngineClient.__new__(DockerEngineClient)
        engine.inspect_container_raw = lambda container_id: document
        return engine.declared_ports("a" * 64)

    def test_a_stopped_container_keeps_its_ports_in_its_settings(self):
        self.assertEqual(self.ports(inspected([(8342, 8080)])), [{"private_port": 8080, "public_port": 8342, "type": "tcp"}])

    def test_the_host_network_uses_what_the_image_exposes(self):
        self.assertEqual(self.ports(inspected(network="host", exposed=[16601])), [{"private_port": 16601, "public_port": 16601, "type": "tcp"}])

    def test_odd_documents_are_no_ports(self):
        for document in ({}, {"HostConfig": None}, {"HostConfig": {"PortBindings": {"80/tcp": None, "x": [{"HostPort": "1"}], "81/tcp": [{"HostPort": ""}], "82/tcp": [None]}}}):
            self.assertEqual(self.ports(document), [])


class HomeTests(unittest.TestCase):
    setUp_base, tearDown = earlier.AutoCardTests.setUp, earlier.AutoCardTests.tearDown
    cards = earlier.AutoCardTests.cards

    def setUp(self):
        self.setUp_base()
        self.engine.items = [container("a", "jellyfin", [(8096, 8096)]), container("b", "reader", state="exited"), container("c", "lucky"),
                             container("d", "iyuuplus", state="exited"), container("e", "redis"), container("f", "qnap-monitoring", [(3300, 3300)])]
        documents = {"b" * 64: inspected([(8342, 8080)]), "c" * 64: inspected(network="host", exposed=[16601])}
        self.asked = []

        def declared(container_id):
            self.asked.append(container_id)
            engine = DockerEngineClient.__new__(DockerEngineClient)
            engine.inspect_container_raw = lambda _id: documents.get(container_id, inspected())
            return engine.declared_ports(container_id)

        self.engine.declared_ports = declared
        self.engine.mutations_enabled = True
        self.remote.nodes = []
        self.status = ContainerStatus(lambda: self.engine, lambda: None)
        self.request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(container_status=self.status, auto_container_cards=self.service, app_db=self.db, docker_engine=self.engine, remote_node_manager=None)))

    def others(self, role="admin", **extra):
        self.status.forget_lists()
        return [(item["name"], item["state"]) for item in desktop._others(self.request, self.navigation, {"role": role, **extra})]

    def test_stopped_and_host_network_containers_get_a_tile(self):
        self.service.scan()
        cards = self.cards()
        self.assertEqual(cards["阅读"]["internal_url"], "http://192.168.2.210:8342")
        self.assertEqual(cards["Lucky"]["internal_url"], "http://192.168.2.210:16601")
        self.assertNotIn("redis", cards)
        before = len(self.asked)
        self.service.scan()
        self.assertEqual(len(self.asked), before, "settings of a container never change: asked once")

    def test_a_tile_moves_once_its_app_is_known(self):
        from app.services import app_catalog
        with mock.patch.object(app_catalog, "match", return_value=None):
            self.service.scan()
        cards = self.cards()
        self.assertIn("jellyfin", cards)
        self.navigation.update_card(cards["reader"]["card_id"], {"title": "我的书"})
        result = self.service.scan()
        groups = {group["group_id"]: group["name"] for group in self.navigation.list_groups(True)}
        cards = self.cards()
        self.assertEqual((groups[cards["Jellyfin"]["group_id"]], cards["Jellyfin"]["icon_ref"]), ("影音", "builtin:jellyfin"))
        self.assertEqual(groups[cards["我的书"]["group_id"]], "影音", "a name given by hand stays")
        self.assertGreater(result["sorted"], 0)
        self.assertEqual(self.service.scan()["sorted"], 0, "once")

    def test_the_rest_is_listed_with_the_stopped_ones_first(self):
        self.service.scan()
        self.assertEqual(self.others(), [("iyuuplus", "exited"), ("redis", "running")], "the panel itself is left out")

    def test_removed_tiles_and_protected_containers_do_not_come_back(self):
        self.service.scan()
        self.navigation.delete_card(self.cards()["阅读"]["card_id"])
        self.service.scan()
        self.assertNotIn("reader", [name for name, _ in self.others()])
        protected_containers.save(self.db, ["iyuuplus"])
        self.assertEqual(self.others("viewer"), [("redis", "running")])
        self.assertIn(("iyuuplus", "exited"), self.others("admin"))
        self.assertEqual(self.others("admin", display_link_id="wall"), [])

    def test_a_home_page_arranged_by_hand_is_left_alone(self):
        self.service.save_settings({"enabled": False})
        self.assertEqual(self.others(), [])

    def test_tiles_carry_what_the_menu_needs(self):
        self.service.scan()
        entries = {card["title"]: self.status.for_cards([card])[card["card_id"]] for card in self.cards().values()}
        self.assertEqual((entries["阅读"]["state"], entries["阅读"]["id"], entries["阅读"]["name"], entries["阅读"]["node_id"]), ("exited", "b" * 64, "reader", "local"))

    def test_a_change_is_seen_at_once(self):
        self.service.scan()
        card = self.cards()["Jellyfin"]
        self.assertEqual(self.status.for_cards([card])[card["card_id"]]["state"], "running")
        self.engine.items[0]["state"] = "exited"
        self.assertEqual(self.status.for_cards([card])[card["card_id"]]["state"], "running", "answers are kept for a moment")
        self.status.forget_lists()
        self.assertEqual(self.status.for_cards([card])[card["card_id"]]["state"], "exited")

    def test_who_may_act(self):
        for user, nodes in (({"role": "admin"}, ["local"]), ({"role": "operator"}, ["local"]), ({"role": "viewer"}, []), ({"role": "admin", "display_link_id": "wall"}, [])):
            self.assertEqual(desktop._operations(self.request, user)["nodes"], nodes)
        self.engine.mutations_enabled = False
        self.assertEqual(desktop._operations(self.request, {"role": "admin"}), {"allowed": True, "nodes": []})
        manager = SimpleNamespace(list_nodes=lambda: [{"node_id": "one", "mutations_enabled": True}, {"node_id": "two", "mutations_enabled": False}])
        self.request.app.state.remote_node_manager = manager
        with mock.patch.dict(os.environ, {"QNAP_REMOTE_MUTATIONS_ENABLED": "true"}):
            self.assertEqual(desktop._operations(self.request, {"role": "admin"})["nodes"], ["one"])

    def test_the_panel_does_not_stop_itself(self):
        import asyncio
        self.engine.inspect_container = lambda container_id: {"name": "qnap-monitoring"}
        with mock.patch.object(docker, "_guard_protected"), self.assertRaises(docker.HTTPException) as caught:
            asyncio.run(docker.enqueue_container_stop("f" * 64, self.request, {"role": "admin", "id": 1}))
        self.assertEqual(caught.exception.detail["code"], "management_container")


if __name__ == "__main__":
    unittest.main()
