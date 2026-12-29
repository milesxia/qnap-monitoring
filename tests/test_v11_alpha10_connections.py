"""Connecting a service: addresses as people copy them, errors told apart, a step-by-step test, other addresses."""
from __future__ import annotations

import asyncio
import json
import os
import socket
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from urllib.parse import urlsplit

from app.api import integrations
from app.services import container_addresses, service_panels
from app.services.integration_engine import adapters, diagnosis
from app.services.integration_engine.addresses import tidy_address
from app.services.integration_engine.http import IntegrationError, request_json
from app.services.integration_engine.manager import IntegrationManager
from app.storage.navigation_db import NavigationStore

KEY = "k" * 32


class Emby:
    """An Emby server that can be slow, or sit behind something that only knows some of its paths."""

    def __init__(self, *, only: str | None = None, slow: tuple[str, ...] = (), page: bool = False, status: int | None = None, port: int = 0, host: str = "127.0.0.1"):
        outer = self
        self.asked: list[str] = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                path = urlsplit(self.path).path
                outer.asked.append(path)
                prefix = "/emby" if path.startswith("/emby/") else ""
                short = path[len(prefix):]
                if status:
                    return self.answer(status, {})
                if page or (only is not None and prefix != only):
                    return self.answer(200, "<!doctype html><title>Web</title>") if page else self.answer(404, {})
                if self.headers.get("X-Emby-Token") != KEY:
                    return self.answer(401, {})
                if short in slow:
                    outer.gate.wait(8)
                    return self.answer(200, {})
                table = {"/System/Info": {"Version": "4.9.1.80", "ServerName": "home", "Id": "1"}, "/Sessions": [{"UserName": "a", "NowPlayingItem": {"Name": "Film", "Id": "9"}}],
                         "/Items/Counts": {"MovieCount": 3, "SeriesCount": 2}, "/Users": [{}, {}], "/Library/VirtualFolders": [{"Name": "电影"}], "/Items": {"Items": []}}
                return self.answer(200 if short in table else 404, table.get(short, {}))

            def answer(self, code, value):
                body = value.encode() if isinstance(value, str) else json.dumps(value).encode()
                try:
                    self.send_response(code)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass

            def log_message(self, *args):
                return

        self.gate = threading.Event()
        self.server = ThreadingHTTPServer((host, port), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.gate.set()
        self.server.shutdown()
        self.server.server_close()


def closed_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def emby(url: str, key: str = KEY, **settings) -> dict:
    return {"instance_id": None, "provider_id": "emby", "name": "Emby", "base_url": url, "credentials": {"api_key": key}, "settings": settings}


class AddressTests(unittest.TestCase):
    def test_addresses_as_people_copy_them(self):
        for provider, raw, expected in (
            ("emby", "192.168.2.210:8098", "http://192.168.2.210:8098"),
            ("emby", " http://192.168.2.210:8098/web/index.html#!/home?serverId=1 ", "http://192.168.2.210:8098"),
            ("emby", "http://nas:8096/emby/", "http://nas:8096"),
            ("emby", "http：//192.168.2.210：8098", "http://192.168.2.210:8098"),
            ("emby", "nas.example.com:8920", "https://nas.example.com:8920"),
            ("emby", "HTTPS://nas.example.com/media/web/", "https://nas.example.com/media"),
            ("transmission", "http://nas:9091/transmission/web/", "http://nas:9091"),
            ("qbittorrent", "http://nas:8080/#/torrents", "http://nas:8080"),
            ("jackett", "http://nas:9117/UI/Dashboard#q", "http://nas:9117"),
            ("home_assistant", "http://nas:8123/lovelace/0", "http://nas:8123"),
            ("sonarr", "http://nas/sonarr", "http://nas/sonarr"),
            ("emby", "", ""), ("emby", "ftp://nas", "ftp://nas"), ("emby", "http://a:b@nas", "http://a:b@nas"),
        ):
            with self.subTest(raw):
                self.assertEqual(tidy_address(provider, raw), expected)


class EmbyTests(unittest.TestCase):
    def setUp(self):
        adapters._EXTRAS.clear()

    def test_the_documented_path_comes_first_and_the_short_one_still_works(self):
        for only in (None, "/emby", ""):
            with self.subTest(only), Emby(only=only) as server:
                data = adapters.EmbyAdapter().collect(emby(server.url))
                self.assertEqual((data["version"], data["active_sessions"], data["media_total_items"], data["user_count"]), ("4.9.1.80", 1, 5, 2))
                self.assertEqual(data["api_prefix"], "" if only == "" else "/emby")
                self.assertNotIn("partial_errors", data)

    def test_a_slow_library_does_not_stop_the_connection(self):
        with Emby(slow=("/Items/Counts",)) as server:
            data = IntegrationManager.read(emby(server.url, timeout_seconds=2), strict=True)
        self.assertEqual((data["version"], data["active_sessions"], data["user_count"], data["partial_errors"]), ("4.9.1.80", 1, 2, {"/Items/Counts": "TIMEOUT"}))
        with Emby(slow=("/Sessions",)) as server:
            data = IntegrationManager.read(emby(server.url, timeout_seconds=2), strict=True)
        self.assertEqual((data["media_total_items"], data["partial_errors"]), (5, {"/Sessions": "TIMEOUT"}))

    def test_a_wrong_key_is_not_tried_on_the_other_path(self):
        with Emby() as server:
            with self.assertRaises(IntegrationError) as caught:
                IntegrationManager.read(emby(server.url, "wrong"), strict=True)
        self.assertEqual((caught.exception.code, caught.exception.shown, caught.exception.request, server.asked), ("authentication_failed", "HTTP_401", "GET /emby/System/Info", ["/emby/System/Info"]))


class ErrorCodeTests(unittest.TestCase):
    def shown(self, call) -> str:
        with self.assertRaises(IntegrationError) as caught:
            call()
        self.assertTrue(str(caught.exception))
        return caught.exception.shown

    def test_each_reason_has_its_own_code(self):
        def odd(reply: bytes):
            server = socket.create_server(("127.0.0.1", 0))

            def run():
                peer, _ = server.accept()
                peer.recv(4096)
                if reply:
                    peer.sendall(reply)
                peer.close()

            threading.Thread(target=run, daemon=True).start()
            self.addCleanup(server.close)
            return f"http://127.0.0.1:{server.getsockname()[1]}"

        self.assertEqual(self.shown(lambda: request_json(f"http://127.0.0.1:{closed_port()}", "/")), "CONN_REFUSED")
        self.assertEqual(self.shown(lambda: request_json(odd(b""), "/")), "CONN_RESET")
        self.assertEqual(self.shown(lambda: request_json(odd(b"SSH-2.0-OpenSSH\r\n"), "/")), "NOT_HTTP")
        self.assertEqual(self.shown(lambda: request_json(odd(b"HTTP/1.1 302 Found\r\nLocation: https://x/\r\nContent-Length: 0\r\n\r\n"), "/")), "REDIRECT")
        self.assertEqual(self.shown(lambda: request_json(odd(b"HTTP/1.1 200 OK\r\nContent-Length: 6\r\n\r\n<html>"), "/")), "NOT_API")
        self.assertEqual(self.shown(lambda: request_json(odd(b"HTTP/1.1 502 Bad\r\nContent-Length: 0\r\n\r\n"), "/")), "HTTP_502")
        self.assertEqual(self.shown(lambda: request_json("http://127.0.0.1:1", "/", headers={"X-Emby-Token": "密钥"})) in {"KEY_CHARACTERS", "CONN_REFUSED"}, True)
        with mock.patch("app.services.integration_engine.security.socket.getaddrinfo", side_effect=socket.gaierror(-2, "x")):
            self.assertEqual(self.shown(lambda: request_json("http://nas.invalid", "/")), "DNS_FAILED")
        for number, code in ((113, "NO_ROUTE"), (101, "NO_ROUTE"), (110, "TIMEOUT")):
            with mock.patch("app.services.integration_engine.http.guarded_connection", side_effect=OSError(number, "x")):
                self.assertEqual(self.shown(lambda: request_json("http://192.168.9.9", "/")), code)

    def test_every_hint_belongs_to_a_code(self):
        self.assertTrue(all(code.upper() == code for code in diagnosis.HINTS))
        self.assertTrue(diagnosis.hint("HTTP_500"))
        self.assertEqual(diagnosis.hint("SOMETHING"), "")


class TestButtonTests(unittest.TestCase):
    def setUp(self):
        adapters._EXTRAS.clear()
        container_addresses._KEPT.clear()
        self.folder = tempfile.TemporaryDirectory()
        self.manager = IntegrationManager(self.folder.name)
        self.navigation = NavigationStore(Path(self.folder.name) / "app.db")
        self.navigation.initialize()
        self.containers: list[dict] = []
        self.details: dict[str, dict] = {}
        engine = SimpleNamespace(list_containers=lambda limit: {"items": self.containers}, inspect_container_raw=lambda key: self.details[key])
        self.request = SimpleNamespace(url=SimpleNamespace(hostname="127.0.0.1"), app=SimpleNamespace(state=SimpleNamespace(
            integration_manager=self.manager, docker_engine=engine, navigation_store=self.navigation, app_db=SimpleNamespace(audit=mock.Mock(), path=Path(self.folder.name) / "app.db"), auto_container_cards=None)))
        self.user = {"id": 1, "username": "admin", "role": "admin"}

    def tearDown(self):
        self.folder.cleanup()

    def try_out(self, url: str, key: str = KEY, instance_id: str | None = None, container: str | None = None) -> dict:
        return asyncio.run(integrations.test_panel(integrations.PanelInput(provider_id="emby", base_url=url, credentials={"api_key": key} if key else {}, container=container), self.request, instance_id, self.user))

    @staticmethod
    def states(report: dict) -> list[tuple[str, str]]:
        return [(step["key"], step["state"]) for step in report["steps"]]

    def test_a_working_connection_shows_every_step_and_stores_nothing(self):
        with Emby() as server:
            report = self.try_out(f"127.0.0.1:{server.port}/web/index.html#!/home")
        self.assertEqual((report["ok"], report["version"], self.states(report)), (True, "4.9.1.80", [("address", "ok"), ("port", "ok"), ("answer", "ok"), ("key", "ok"), ("data", "ok")]))
        self.assertEqual(self.manager.list_instances(), [])

    def test_failures_name_the_step_a_code_and_a_remedy(self):
        with Emby() as server:
            wrong, none = self.try_out(server.url, "wrong"), self.try_out(server.url, "")
        self.assertEqual((wrong["error_code"], wrong["request"], self.states(wrong)[-2:]), ("HTTP_401", "GET /emby/System/Info", [("answer", "ok"), ("key", "bad")]))
        self.assertEqual((none["error_code"], self.states(none)), ("KEY_MISSING", [("address", "ok"), ("port", "ok"), ("key", "bad")]))
        shut = self.try_out(f"http://127.0.0.1:{closed_port()}")
        self.assertEqual((shut["error_code"], self.states(shut), shut["better"]), ("CONN_REFUSED", [("address", "ok"), ("port", "bad")], None))
        with Emby(page=True) as server:
            page = self.try_out(server.url)
        self.assertEqual((page["error_code"], self.states(page)[-1]), ("NOT_API", ("answer", "bad")))
        self.assertEqual(self.try_out("http://a:b@nas")["error_code"], "ADDRESS")
        for report in (wrong, none, shut, page):
            self.assertTrue(report["message"] and report["hint"])
            self.assertNotIn(KEY, json.dumps(report))

    def test_another_address_of_the_same_container_is_found(self):
        with Emby() as server:
            self.containers[:] = [{"id": "e" * 64, "names": ["embyserver"], "image": "amilys/embyserver:beta", "state": "running", "ports": [{"PrivatePort": 8096, "PublicPort": server.port, "Type": "tcp"}]}]
            self.details["e" * 64] = {"Id": "e" * 64, "HostConfig": {"NetworkMode": "bridge"}, "Config": {}, "State": {}, "NetworkSettings": {"Networks": {}}}
            wrong_port = f"http://127.0.0.1:{closed_port()}"
            with mock.patch.object(integrations, "_nas_address", return_value="127.0.0.1"):
                report = self.try_out(wrong_port)
                refused = self.try_out(wrong_port, "wrong")
                with self.assertRaises(integrations.HTTPException) as caught:
                    asyncio.run(integrations.connect_panel(integrations.PanelInput(provider_id="emby", base_url=wrong_port, credentials={"api_key": KEY}, container="embyserver"), self.request, self.user))
        self.assertEqual(report["better"], {"url": server.url, "accepted": True})
        self.assertEqual(refused["better"], {"url": server.url, "accepted": False})
        detail = caught.exception.detail
        self.assertEqual((detail["error_code"], detail["report"]["better"]["url"], self.manager.list_instances()), ("CONN_REFUSED", server.url, []))

    def test_the_stored_key_is_used_when_the_field_is_left_empty(self):
        with Emby() as server:
            made = asyncio.run(integrations.connect_panel(integrations.PanelInput(provider_id="emby", base_url=server.url, credentials={"api_key": KEY}), self.request, self.user))
            self.assertTrue(self.try_out(server.url, "", made["instance_id"])["ok"])
        with self.assertRaises(integrations.HTTPException):
            self.try_out(server.url, KEY, "missing")
        with self.assertRaises(IntegrationError):
            asyncio.run(self.manager.refresh(made["instance_id"]))
        row = next(item for item in integrations.list_panels(self.request, self.user)["items"] if item["instance_id"] == made["instance_id"])
        self.assertEqual((row["state"], row["error_code"]), ("offline", "CONN_REFUSED"))


class ArrangementTests(unittest.TestCase):
    """The system side of the home page is saved with the account; the browser has the same rules."""

    def test_arrangements_are_cleaned_and_older_ones_kept(self):
        from app.api.auth import SYSTEM_WINDOWS, normalize_appearance_preferences
        everything = {"order": list(SYSTEM_WINDOWS), "sizes": {}, "hidden": []}
        for raw, expected in (
            ({}, {"wide": everything, "phone": None}),
            ({"homeWindows": ["fans", "temps", "x"]}, {"wide": {"order": ["main", "fans", "temps"], "sizes": {}, "hidden": []}, "phone": None}),
            ({"systemLayout": {"wide": {"order": ["fans", "fans", 7], "sizes": {"fans": "narrow", "temps": "huge"}, "hidden": ["cpu", "x"]}, "phone": {"order": []}}},
             {"wide": {"order": ["fans"], "sizes": {"fans": "narrow"}, "hidden": ["cpu"]}, "phone": {"order": [], "sizes": {}, "hidden": []}}),
            ({"systemLayout": "x"}, {"wide": everything, "phone": None}),
        ):
            with self.subTest(raw):
                self.assertEqual(normalize_appearance_preferences(raw)["systemLayout"], expected)
        self.assertEqual([normalize_appearance_preferences(raw)["phoneSwap"] for raw in ({"homeSwap": True}, {"homeSwap": True, "phoneSwap": False}, {})], [True, False, False])


class ContainerAddressTests(unittest.TestCase):
    def setUp(self):
        container_addresses._KEPT.clear()
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        environment = mock.patch.dict(os.environ, {"QNAP_HOST_PROC_ROOT": self.folder.name})
        environment.start()
        self.addCleanup(environment.stop)
        self.addCleanup(self.folder.cleanup)
        table = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n" + "".join(
            f"   {index}: {address}:{port:04X} 00000000:0000 {state} 0:0 00:0 0 0 0 {inode} 1\n"
            for index, (address, port, state, inode) in enumerate((("00000000", 8098, "0A", 11), ("0100007F", 9000, "0A", 12), ("00000000", 22, "0A", 13), ("00000000", 8099, "01", 14))))
        for pid, group, inodes in ((50, "c" * 64, (12,)), (51, "c" * 64, (11, 14)), (60, "other", (13,))):
            (self.root / str(pid) / "net").mkdir(parents=True)
            (self.root / str(pid) / "fd").mkdir()
            (self.root / str(pid) / "net" / "tcp").write_text(table)
            (self.root / str(pid) / "cgroup").write_text(f"0::/docker/{group}\n")
            for inode in inodes:
                os.symlink(f"socket:[{inode}]", self.root / str(pid) / "fd" / str(inode))

    def engine(self, mode: str, address: str = ""):
        item = {"Id": "c" * 64, "HostConfig": {"NetworkMode": mode}, "Config": {"ExposedPorts": {"8096/tcp": {}, "7359/udp": {}}}, "State": {"Pid": 50}, "NetworkSettings": {"Networks": {"n": {"IPAddress": address}}}}
        return SimpleNamespace(inspect_container_raw=lambda key: item, list_containers=lambda limit: {"items": [{"id": "c" * 64, "names": ["embyserver"], "image": "emby/embyserver", "state": "running", "ports": []}]})

    def test_on_the_host_network_only_its_own_ports_count(self):
        engine = self.engine("host")
        self.assertEqual(container_addresses.listening_ports("c" * 64, 50, True), [8098])
        container = service_panels._containers(engine)[0]
        self.assertEqual(service_panels.suggested_url(container, "192.168.2.210", engine), "http://192.168.2.210:8098", "the port set inside Emby, not the usual one")

    def test_a_container_with_an_address_of_its_own(self):
        engine = self.engine("qnet-static", "192.168.2.33")
        container = service_panels._containers(engine)[0]
        self.assertEqual(container_addresses.listening_ports("c" * 64, 50, False), [22, 8098])
        with mock.patch.object(container_addresses, "listening_ports", return_value=[8096]):
            self.assertEqual(service_panels.suggested_url(container, "192.168.2.210", engine), "http://192.168.2.33:8096")
        cards = [{"card_id": "a", "title": "Emby", "card_type": "custom", "internal_url": "http://192.168.2.210:18098", "settings": {}}]
        with mock.patch.object(service_panels, "gateway", return_value="172.17.0.1"):
            self.assertEqual(service_panels.other_addresses(engine, cards, "emby", "embyserver", "192.168.2.210"), ["http://192.168.2.210:18098", "http://192.168.2.33:8096"])

    def test_the_gateway_comes_from_the_route_table(self):
        table = self.root / "route"
        table.write_text("Iface\tDestination\tGateway\tFlags\neth0\t00000000\t010011AC\t0003\neth0\t000011AC\t00000000\t0001\n")
        self.assertEqual(container_addresses.gateway(table), "172.17.0.1")
        self.assertEqual(container_addresses.gateway(self.root / "none"), "")


if __name__ == "__main__":
    unittest.main()
