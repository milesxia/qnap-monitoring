"""Display links, automatic proxy trust and SSH connection diagnosis."""
from __future__ import annotations

import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.requests import Request

from app.api import auth as auth_api
from app.api import display as display_api
from app.api import users as users_api
from app.auth import login_guard
from app.auth.login_guard import LoginGuard, client_address, is_lan_request
from app.services.remote_nodes import ssh as ssh_module
from app.storage.app_db import AppDB

ADMIN_PW = "admin-pass-1234"
LAN = ("192.168.1.50", 50000)
PUBLIC = ("203.0.113.9", 50000)


def request_from(peer, headers=None):
    raw = [(key.lower().encode(), value.encode()) for key, value in (headers or {}).items()]
    return Request({"type": "http", "method": "GET", "path": "/", "headers": raw, "client": (peer, 1), "scheme": "http",
                    "server": ("panel", 80), "query_string": b"", "root_path": ""})


class AutomaticProxyTrustTests(unittest.TestCase):
    def setUp(self):
        login_guard._gateway_cache.update(value="", at=-1e9)
        self.addCleanup(login_guard._gateway_cache.update, value="", at=-1e9)

    def test_gateway_and_loopback_are_trusted_when_nothing_is_configured(self):
        with mock.patch.dict(os.environ, {"QNAP_TRUSTED_PROXIES": ""}), \
             mock.patch.object(login_guard, "_default_gateway", return_value="172.17.0.1"):
            proxied = request_from("172.17.0.1", {"X-Forwarded-For": "203.0.113.50"})
            self.assertEqual(client_address(proxied), "203.0.113.50")
            self.assertFalse(is_lan_request(proxied))
            self.assertEqual(client_address(request_from("127.0.0.1", {"X-Forwarded-For": "198.51.100.4"})), "198.51.100.4")
            spoofed = request_from("192.168.1.77", {"X-Forwarded-For": "192.168.1.2"})
            self.assertEqual(client_address(spoofed), "192.168.1.77")

    def test_none_disables_proxy_trust(self):
        with mock.patch.dict(os.environ, {"QNAP_TRUSTED_PROXIES": "none"}), \
             mock.patch.object(login_guard, "_default_gateway", return_value="172.17.0.1"):
            self.assertEqual(client_address(request_from("172.17.0.1", {"X-Forwarded-For": "203.0.113.50"})), "172.17.0.1")


class DisplayLinkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = AppDB(Path(self.tmp.name) / "app.db", "lite", "admin", "initial-pass-123")
        self.db.set_password(1, ADMIN_PW, must_change=False)
        app = FastAPI()
        app.state.app_db = self.db
        app.state.login_guard = LoginGuard(account_limit=3, address_limit=50, window=600, base_lock=60)
        for router in (auth_api.router, users_api.router, display_api.router):
            app.include_router(router)
        self.app = app
        self.env = mock.patch.dict(os.environ, {"QNAP_TRUSTED_PROXIES": "none"})
        self.env.start()
        self.admin = TestClient(app, client=LAN)
        self.assertEqual(self.admin.post("/api/auth/login", json={"username": "admin", "password": ADMIN_PW}).status_code, 200)

    def tearDown(self):
        self.admin.close()
        self.env.stop()
        self.tmp.cleanup()

    def create_link(self, user_id=1):
        response = self.admin.post("/api/display-links", json={"name": "客厅电视", "user_id": user_id})
        self.assertEqual(response.status_code, 200)
        return response.json()

    def screen(self, token, client=LAN):
        device = TestClient(self.app, client=client)
        self.addCleanup(device.close)
        return device, device.post("/api/display/claim", json={"token": token})

    def test_a_lan_screen_gets_a_read_only_viewer_session(self):
        created = self.create_link()
        self.assertTrue(created["path"].startswith("/display/"))
        device, claimed = self.screen(created["token"])
        self.assertEqual(claimed.status_code, 200)
        me = device.get("/api/auth/me").json()["user"]
        self.assertEqual(me["role"], "viewer")
        self.assertTrue(me["display"])
        self.assertEqual(device.post("/api/auth/change-password", json={"current_password": "x", "new_password": "y" * 12}).status_code, 403)
        self.assertEqual(device.get("/api/auth/sessions").status_code, 403)
        self.assertEqual(device.get("/api/users").status_code, 403)

    def test_public_addresses_cannot_claim_or_reuse_a_display_session(self):
        created = self.create_link()
        _, refused = self.screen(created["token"], client=PUBLIC)
        self.assertEqual(refused.status_code, 403)
        device, claimed = self.screen(created["token"])
        self.assertEqual(claimed.status_code, 200)
        outside = TestClient(self.app, client=PUBLIC, cookies={"qnap_session": device.cookies.get("qnap_session")})
        self.addCleanup(outside.close)
        self.assertEqual(outside.get("/api/auth/me").status_code, 403)

    def test_invalid_tokens_are_throttled(self):
        for _ in range(3):
            self.assertEqual(self.screen("x" * 43)[1].status_code, 404)
        self.assertEqual(self.screen(self.create_link()["token"])[1].status_code, 429)

    def test_revoking_a_link_ends_its_screens_but_account_actions_do_not(self):
        created = self.create_link()
        device, _ = self.screen(created["token"])
        self.admin.post("/api/users/1/sessions/revoke-all")
        self.db.set_password(1, ADMIN_PW, must_change=False)
        self.assertEqual(device.get("/api/auth/me").status_code, 200)
        listed = self.admin.get("/api/display-links")
        self.assertEqual(listed.status_code, 401)  # the admin's own password reset signed this browser out
        self.admin.post("/api/auth/login", json={"username": "admin", "password": ADMIN_PW})
        link_id = self.admin.get("/api/display-links").json()["items"][0]["link_id"]
        self.assertEqual(self.admin.delete(f"/api/display-links/{link_id}").status_code, 200)
        self.assertEqual(device.get("/api/auth/me").status_code, 401)


class SshDiagnoseTests(unittest.TestCase):
    def serve(self, payload):
        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]

        def answer():
            try:
                conn, _ = server.accept()
                if payload:
                    conn.sendall(payload)
                conn.close()
            finally:
                server.close()

        threading.Thread(target=answer, daemon=True).start()
        return port

    def diagnose(self, port):
        loopback = [(socket.AF_INET, socket.SOCK_STREAM, 6, ("127.0.0.1", port))]
        with mock.patch.object(ssh_module, "_resolved_addresses", return_value=loopback):
            return ssh_module.diagnose_tcp("nas.lan", port)

    def test_ssh_banner_is_recognised(self):
        result = self.diagnose(self.serve(b"SSH-2.0-OpenSSH_9.6\r\n"))
        self.assertEqual((result["code"], result["reachable"]), ("ssh_ok", True))

    def test_other_services_are_reported_as_not_ssh(self):
        self.assertEqual(self.diagnose(self.serve(b"HTTP/1.1 400 Bad Request\r\n"))["code"], "not_ssh")

    def test_closed_ports_are_reported_as_refused(self):
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        self.assertEqual(self.diagnose(port)["code"], "connection_refused")



class FrontendWiringTests(unittest.TestCase):
    def test_display_route_and_settings_are_wired(self):
        root = Path(__file__).resolve().parents[1] / "frontend" / "src"
        self.assertIn("path: '/display/:token'", (root / "router.js").read_text(encoding="utf-8"))
        claim = (root / "DisplayClaim.vue").read_text(encoding="utf-8")
        self.assertIn("replaceState", claim)
        self.assertLess(claim.index("replaceState"), claim.index("/api/display/claim"))
        app_vue = (root / "App.vue").read_text(encoding="utf-8")
        # Wall screens get no Settings buttons (header and phone bar) and no light/dark switch.
        self.assertEqual(app_vue.count('v-if="!user?.display"'), 3)


if __name__ == "__main__":
    unittest.main()
