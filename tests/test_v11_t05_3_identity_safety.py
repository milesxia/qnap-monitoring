from __future__ import annotations

import copy
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import socket
import socketserver
import sqlite3
import tempfile
import threading
import unittest
from urllib.parse import parse_qs, urlsplit

from app.services.docker_engine import DockerEngineClient
from app.services.navigation_identity import (
    NavigationIdentityService, fingerprint_from_item, inventory_is_complete,
)
from app.services.navigation_reconciliation import NavigationReconciliation
from app.storage.navigation_db import NavigationStore
from app.storage.navigation_discovery_db import NavigationDiscoveryStore, candidate_identity
from app.storage.navigation_identity_db import NavigationIdentityStore


OLD_ID = "a" * 64
NEW_ID = "b" * 64
OTHER_ID = "c" * 64


def raw_container(container_id=OLD_ID, *, name="emby", image="emby/embyserver:4.8.10", labels=None):
    return {
        "Id": container_id, "Names": ["/" + name] if name else [], "Image": image,
        "State": "running", "Status": "Up 3 days", "Created": 1,
        "Ports": [{"PrivatePort": 8096, "PublicPort": 18096, "Type": "tcp"}],
        "Mounts": [{"Type": "bind", "Source": "/share/Container/Emby/config", "Destination": "/config", "RW": True}],
        "NetworkSettings": {"Networks": {"bridge": {}}},
        "Labels": dict(labels or {}),
    }


class RawResponseEngine(DockerEngineClient):
    """Use the production list mapper with Docker-shaped fixture responses."""
    def __init__(self, items):
        super().__init__(enabled=True)
        self.items = items
        self.requested_paths = []

    def _request(self, path, **kwargs):
        self.requested_paths.append(path)
        query = parse_qs(urlsplit(path).query)
        return copy.deepcopy(self.items[:int(query["limit"][0])])


@contextmanager
def unix_daemon(items):
    """Exercise the actual Unix socket HTTP transport; never contact host Docker."""
    with tempfile.TemporaryDirectory(prefix="nav-daemon-") as temp:
        path = str(Path(temp) / "docker.sock")

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.server.requests.append(self.path)
                parsed = urlsplit(self.path)
                if parsed.path == "/version":
                    response = {"ApiVersion": "1.45", "Version": "fixture", "Os": "linux"}
                elif parsed.path == "/v1.45/containers/json":
                    query = parse_qs(parsed.query)
                    response = self.server.items[:int(query["limit"][0])]
                else:
                    self.send_error(404)
                    return
                body = json.dumps(response).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        try:
            server = socketserver.UnixStreamServer(path, Handler)
        except PermissionError as exc:
            raise unittest.SkipTest("This execution environment does not permit Unix socket fixtures") from exc
        server.items = items
        server.requests = []
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        try:
            yield DockerEngineClient(path, timeout=1, enabled=True), server
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


class IdentitySafetyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "app.db"
        self.navigation = NavigationStore(self.path)
        self.identities = NavigationIdentityStore(self.path)
        self.discovery = NavigationDiscoveryStore(self.path)
        self.group = self.navigation.create_group("Media")
        self.card = self.navigation.create_card({
            "card_type": "container", "container_id": OLD_ID, "node_id": "local",
            "title": "My personal media", "group_id": self.group["group_id"],
            "icon_ref": "builtin:emby", "internal_url": "http://192.168.10.2:18096",
            "external_url": "https://media.example.com", "manual_lock": True,
            "sort_order": 9, "desktop_layout": {"x": 2, "width": 4},
            "mobile_layout": {"y": 3, "height": 2}, "settings": {"keep": "custom"},
        })
        with sqlite3.connect(self.path) as conn:
            conn.execute("CREATE TABLE navigation_lucky_mappings(card_id TEXT PRIMARY KEY, rule_key TEXT)")
            conn.execute("INSERT INTO navigation_lucky_mappings VALUES(?, ?)", (self.card["card_id"], "media-rule"))

    def tearDown(self):
        self.temp.cleanup()

    def observe(self, items):
        return NavigationIdentityService(self.identities, RawResponseEngine(items)).reconcile_engine_inventory()

    def assert_kept(self):
        self.assertEqual(self.navigation.get_card(self.card["card_id"])["container_id"], OLD_ID)

    def assert_metadata_preserved(self):
        after = self.navigation.get_card(self.card["card_id"])
        for key, value in self.card.items():
            if key not in {"container_id", "updated_at"}:
                self.assertEqual(after[key], value, key)
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(conn.execute("SELECT rule_key FROM navigation_lucky_mappings WHERE card_id=?", (self.card["card_id"],)).fetchone()[0], "media-rule")

    def test_registered_same_name_unrelated_container_does_not_rebind(self):
        self.assertEqual(self.observe([raw_container()])["bound"], 1)
        replacement = raw_container(NEW_ID, image="postgres:17")
        replacement["Ports"] = [{"PrivatePort": 5432, "PublicPort": 15432, "Type": "tcp"}]
        replacement["Mounts"] = []
        self.assertEqual(self.observe([replacement])["rebound"], 0)
        # The identity mapping remains present: this is the V3 fast-path bug.
        self.assertIsNotNone(self.identities.get_by_card(self.card["card_id"]))
        self.assert_kept()

    def test_same_name_and_port_without_same_image_or_mounts_is_insufficient(self):
        old = raw_container()
        old["Mounts"] = []
        self.observe([old])
        replacement = raw_container(NEW_ID, image="unrelated/server:1")
        replacement["Mounts"] = []
        self.assertEqual(self.observe([replacement])["rebound"], 0)
        self.assert_kept()

    def test_same_name_image_with_different_data_mount_requires_manual_choice(self):
        self.observe([raw_container()])
        replacement = raw_container(NEW_ID, image="emby/embyserver:4.9")
        replacement["Mounts"][0]["Source"] = "/share/Container/OtherEmby/config"
        self.assertEqual(self.observe([replacement])["rebound"], 0)
        self.assert_kept()

    def test_tag_update_reuses_card_and_keeps_all_custom_metadata(self):
        self.observe([raw_container()])
        replacement = raw_container(NEW_ID, image="emby/embyserver:4.9")
        self.assertEqual(self.observe([replacement])["rebound"], 1)
        self.assertEqual(self.navigation.get_card(self.card["card_id"])["container_id"], NEW_ID)
        self.assert_metadata_preserved()

    def test_production_list_mapper_supports_rename_using_hashed_runtime_metadata(self):
        self.observe([raw_container()])
        replacement = raw_container(NEW_ID, name="emby-renamed", image="emby/embyserver:4.9")
        self.assertEqual(self.observe([replacement])["rebound"], 1)
        mapping = self.identities.get_by_card(self.card["card_id"])
        self.assertTrue(mapping["fingerprint"]["mounts_sig"])
        self.assertTrue(mapping["fingerprint"]["networks_sig"])
        self.assertNotIn("/share/", json.dumps(mapping["fingerprint"]))
        self.assert_metadata_preserved()

    @unittest.skipUnless(hasattr(socket, "AF_UNIX"), "Unix socket transport requires Unix")
    def test_real_unix_http_mapper_supplies_rename_fingerprint_and_preserves_metadata(self):
        with unix_daemon([raw_container()]) as (engine, server):
            service = NavigationIdentityService(self.identities, engine)
            self.assertEqual(service.reconcile_engine_inventory()["bound"], 1)
            server.items = [raw_container(NEW_ID, name="emby-renamed", image="emby/embyserver:4.9")]
            self.assertEqual(service.reconcile_engine_inventory()["rebound"], 1)
            self.assertTrue(any("limit=201" in path for path in server.requests))
        self.assert_metadata_preserved()
        mapping = self.identities.get_by_card(self.card["card_id"])
        self.assertNotIn("/share/", json.dumps(mapping["fingerprint"]))

    def test_live_old_id_without_identity_metadata_blocks_rebind(self):
        labels = {"qnap.monitoring.app-id": "media-server"}
        self.observe([raw_container(labels=labels)])
        replacement = raw_container(NEW_ID, labels=labels)
        old_alive = {"Id": OLD_ID, "Names": [], "Image": "", "Labels": {}}
        self.assertEqual(self.observe([replacement, old_alive])["rebound"], 0)
        self.assert_kept()

    def test_duplicate_automatic_name_keys_do_not_use_fingerprint_tie_breaker(self):
        self.observe([raw_container()])
        first = raw_container(NEW_ID)
        second = raw_container(OTHER_ID)
        second["Mounts"] = []
        result = self.observe([first, second])
        self.assertEqual(result["rebound"], 0)
        self.assertGreater(result["ambiguous"], 0)
        self.assert_kept()

    def test_different_explicit_compose_scope_cannot_fall_back_to_metadata(self):
        labels = {
            "com.docker.compose.project": "media", "com.docker.compose.service": "emby",
            "com.docker.compose.container-number": "1",
            "com.docker.compose.project.working_dir": "/share/Container/project-a",
        }
        self.observe([raw_container(labels=labels)])
        labels["com.docker.compose.project.working_dir"] = "/share/Container/project-b"
        self.assertEqual(self.observe([raw_container(NEW_ID, labels=labels)])["rebound"], 0)
        self.assert_kept()

    def test_matching_compose_identity_still_supports_image_and_name_change(self):
        labels = {"com.docker.compose.project": "media", "com.docker.compose.service": "emby", "com.docker.compose.container-number": "1"}
        self.observe([raw_container(labels=labels)])
        self.assertEqual(self.observe([raw_container(NEW_ID, name="new-name", image="linuxserver/emby:latest", labels=labels)])["rebound"], 1)
        self.assert_metadata_preserved()

    def test_new_engine_can_prove_exactly_two_hundred_is_complete(self):
        self.observe([raw_container()])
        items = [raw_container(NEW_ID)] + [raw_container(f"{n:064x}", name=f"other-{n}", image="different/image:1") for n in range(1, 200)]
        response = RawResponseEngine(items).list_containers(200)
        self.assertTrue(inventory_is_complete(response))
        self.assertEqual(self.observe(items)["rebound"], 1)

    @unittest.skipUnless(hasattr(socket, "AF_UNIX"), "Unix socket transport requires Unix")
    def test_real_unix_http_probe_detects_hidden_old_container_beyond_limit(self):
        self.observe([raw_container()])
        items = [raw_container(NEW_ID)] + [raw_container(f"{n:064x}", name=f"other-{n}") for n in range(1, 200)] + [raw_container()]
        with unix_daemon(items) as (engine, server):
            response = engine.list_containers(200)
            self.assertTrue(response["truncated"])
            self.assertFalse(response["inventory_complete"])
            self.assertEqual(len(response["items"]), 200)
            self.assertEqual(NavigationIdentityService(self.identities, engine).reconcile_engine_inventory()["rebound"], 0)
        self.assert_kept()

    def test_legacy_full_page_without_extra_probe_is_not_assumed_complete(self):
        items = [{"id": f"{n:064x}"} for n in range(200)]
        self.assertFalse(inventory_is_complete({"items": items, "limit": 200, "truncated": False}))

    def test_malformed_inventory_does_not_mark_old_candidate_missing(self):
        reconciliation = NavigationReconciliation(self.discovery, self.navigation, self.identities)
        reconciliation.reconcile(RawResponseEngine([raw_container()]), apply=True)
        result = reconciliation.reconcile(RawResponseEngine([raw_container(NEW_ID), {"Id": "invalid-id"}]), apply=True)
        self.assertFalse(result["inventory_complete"])
        self.assertEqual(result["marked_missing"], 0)
        self.assertEqual(result["identity_reconciliation"]["rebound"], 0)
        self.assertEqual(self.discovery.get_candidate(candidate_identity("local", OLD_ID))["presence_state"], "active")
        self.assert_kept()

    def test_duplicate_inventory_id_is_not_used_for_absence_detection(self):
        self.observe([raw_container()])
        result = self.observe([raw_container(NEW_ID), raw_container(NEW_ID)])
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["rebound"], 0)
        self.assert_kept()

    def test_explicit_manual_confirmation_can_rebind_a_renamed_container(self):
        self.observe([raw_container()])
        old_key = self.identities.get_by_card(self.card["card_id"])["identity_key"]
        service = NavigationIdentityService(self.identities, RawResponseEngine([raw_container(NEW_ID, name="user-selected", image="different/server:1")]))
        self.assertEqual(service.rebind_confirmed(self.card["card_id"], OLD_ID, NEW_ID, confirm=True)["status"], "rebound")
        self.assertEqual(self.identities.get_by_card(self.card["card_id"])["identity_key"], old_key)
        self.assert_metadata_preserved()

    def test_mount_paths_are_case_sensitive(self):
        original = {"Mounts": [{"Source": "/share/Container/Data", "Destination": "/data", "Type": "bind"}]}
        other = {"Mounts": [{"Source": "/share/container/data", "Destination": "/data", "Type": "bind"}]}
        self.assertNotEqual(fingerprint_from_item(original)["mounts_sig"], fingerprint_from_item(other)["mounts_sig"])

    def test_raw_networksettings_is_used_when_no_normalized_networks_exist(self):
        first = fingerprint_from_item({"NetworkSettings": {"Networks": {"media": {}}}})
        second = fingerprint_from_item({"NetworkSettings": {"Networks": {"apps": {}}}})
        self.assertTrue(first["networks_sig"])
        self.assertNotEqual(first["networks_sig"], second["networks_sig"])

    def test_bare_image_digests_are_not_treated_as_one_shared_repository(self):
        self.assertEqual(fingerprint_from_item({"image": "sha256:" + "1" * 64})["image_repo"], "")
        self.assertEqual(fingerprint_from_item({"image": "sha256:" + "2" * 64})["image_repo"], "")

    def test_truncated_mount_list_does_not_support_rename_guess(self):
        old = raw_container()
        old["Mounts"] = [{"Type": "bind", "Source": f"/share/Container/data-{n}", "Destination": f"/data/{n}", "RW": True} for n in range(65)]
        self.observe([old])
        new = copy.deepcopy(old)
        new.update({"Id": NEW_ID, "Names": ["/renamed"]})
        self.assertEqual(self.observe([new])["rebound"], 0)
        self.assert_kept()


if __name__ == "__main__":
    unittest.main()
