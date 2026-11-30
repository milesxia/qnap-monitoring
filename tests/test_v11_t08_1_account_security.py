"""T08.1: sign-in throttling, forced password change and exposure hardening."""
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from starlette.requests import Request
from starlette.responses import Response

from app.api import auth as auth_api
from app.api import users as users_api
from app.auth.dependencies import current_user
from app.auth.login_guard import LoginGuard, client_address, request_is_https
from app.storage import app_db as app_db_module
from app.storage.app_db import AppDB

ROOT = Path(__file__).resolve().parents[1]
INITIAL = "initial-pass-123"
NEW = "brand-new-pass-456"


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def request_from(peer, headers=None, scheme="http"):
    raw = [(key.lower().encode(), value.encode()) for key, value in (headers or {}).items()]
    return Request({"type": "http", "method": "POST", "path": "/api/auth/login", "headers": raw, "client": (peer, 40000),
                    "scheme": scheme, "server": ("panel.example", 443 if scheme == "https" else 80), "query_string": b"", "root_path": ""})


class LoginGuardTests(unittest.TestCase):
    def guard(self, clock, **overrides):
        options = dict(account_limit=3, address_limit=100, window=600, base_lock=60, max_lock=600, clock=clock)
        options.update(overrides)
        return LoginGuard(**options)

    def test_account_locks_after_the_limit_and_reopens_after_the_cooldown(self):
        clock = Clock()
        guard = self.guard(clock)
        self.assertEqual(guard.record_failure("Admin", "198.51.100.1"), 0)
        self.assertEqual(guard.record_failure("admin", "198.51.100.2"), 0)
        self.assertEqual(guard.record_failure("ADMIN", "198.51.100.3"), 60)
        self.assertGreater(guard.retry_after("admin", "203.0.113.9"), 0)
        clock.now += 61
        self.assertEqual(guard.retry_after("admin", "203.0.113.9"), 0)

    def test_repeat_locks_double_up_to_the_ceiling(self):
        clock = Clock()
        guard = self.guard(clock, account_limit=2, max_lock=150)
        durations = []
        for _ in range(3):
            guard.record_failure("a", "198.51.100.1")
            durations.append(guard.record_failure("a", "198.51.100.1"))
            clock.now += durations[-1] + 1
        self.assertEqual(durations, [60, 120, 150])

    def test_success_resets_the_account_but_not_the_address(self):
        clock = Clock()
        guard = self.guard(clock, account_limit=3, address_limit=4)
        guard.record_failure("a", "198.51.100.1")
        guard.record_failure("a", "198.51.100.1")
        guard.record_success("a")
        self.assertEqual(guard.record_failure("a", "198.51.100.1"), 0)
        self.assertEqual(guard.record_failure("b", "198.51.100.1"), 60)
        self.assertGreater(guard.retry_after("someone-else", "198.51.100.1"), 0)


class ClientAddressTests(unittest.TestCase):
    def test_forwarded_for_is_ignored_unless_the_peer_is_a_trusted_proxy(self):
        with mock.patch.dict(os.environ, {"QNAP_TRUSTED_PROXIES": ""}):
            self.assertEqual(client_address(request_from("203.0.113.9", {"X-Forwarded-For": "198.51.100.1"})), "203.0.113.9")

    def test_trusted_proxy_yields_the_nearest_untrusted_hop(self):
        with mock.patch.dict(os.environ, {"QNAP_TRUSTED_PROXIES": "10.0.0.0/8"}):
            chain = request_from("10.0.0.2", {"X-Forwarded-For": "1.2.3.4, 198.51.100.7, 10.0.0.5"})
            self.assertEqual(client_address(chain), "198.51.100.7")

    def test_ipv6_clients_are_grouped_by_their_64(self):
        self.assertEqual(client_address(request_from("2001:db8:1:2:aaaa::1")), "2001:db8:1:2::/64")

    def test_https_is_detected_directly_or_through_a_trusted_proxy_only(self):
        with mock.patch.dict(os.environ, {"QNAP_TRUSTED_PROXIES": "10.0.0.0/8"}):
            self.assertTrue(request_is_https(request_from("203.0.113.9", scheme="https")))
            self.assertTrue(request_is_https(request_from("10.0.0.2", {"X-Forwarded-Proto": "https"})))
            self.assertFalse(request_is_https(request_from("203.0.113.9", {"X-Forwarded-Proto": "https"})))


class AuthFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "app.db"
        app = FastAPI()
        app.state.app_db = AppDB(self.db_path, "lite", "admin", INITIAL)
        app.state.login_guard = LoginGuard(account_limit=3, address_limit=50, window=600, base_lock=60)
        app.include_router(auth_api.router)
        app.include_router(users_api.router)

        @app.get("/api/probe")
        def probe(user=Depends(current_user)):
            return {"ok": True}

        self.app = app
        self.client = TestClient(app)

    def tearDown(self):
        self.client.close()
        self.tmp.cleanup()

    def login(self, password=INITIAL, username="admin"):
        return self.client.post("/api/auth/login", json={"username": username, "password": password})

    def audit_actions(self):
        with sqlite3.connect(self.db_path) as conn:
            return [row[0] for row in conn.execute("SELECT action FROM audit_logs ORDER BY rowid")]

    def test_initial_password_blocks_everything_but_the_password_change(self):
        response = self.login()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["user"]["must_change_password"])
        self.assertEqual(self.client.get("/api/auth/me").status_code, 200)
        self.assertEqual(self.client.get("/api/probe").status_code, 403)
        self.assertEqual(self.client.get("/api/users").status_code, 403)
        same = self.client.post("/api/auth/change-password", json={"current_password": INITIAL, "new_password": INITIAL})
        self.assertEqual(same.status_code, 400)
        changed = self.client.post("/api/auth/change-password", json={"current_password": INITIAL, "new_password": NEW})
        self.assertEqual(changed.status_code, 200)
        self.assertFalse(changed.json()["user"]["must_change_password"])
        self.assertEqual(self.client.get("/api/probe").status_code, 200)
        self.assertEqual(self.client.get("/api/users").status_code, 200)

    def test_repeated_failures_lock_the_account_even_for_the_right_password(self):
        self.assertEqual(self.login("wrong-password").status_code, 401)
        self.assertEqual(self.login("wrong-password").status_code, 401)
        locked = self.login("wrong-password")
        self.assertEqual(locked.status_code, 429)
        self.assertGreater(int(locked.headers["Retry-After"]), 0)
        self.assertEqual(self.login().status_code, 429)
        self.assertIn("login_failed", self.audit_actions())

    def test_unknown_usernames_are_throttled_and_still_run_a_password_check(self):
        with mock.patch.object(app_db_module, "_burn_password_check", wraps=app_db_module._burn_password_check) as burn:
            self.assertEqual(self.login("x", username="ghost").status_code, 401)
            self.assertEqual(burn.call_count, 1)
        self.login("x", username="ghost")
        self.assertEqual(self.login("x", username="ghost").status_code, 429)

    def test_admin_password_reset_lifts_the_lock(self):
        bob = self.app.state.app_db.create_user("bob", "bob-password-1", "viewer")
        for _ in range(3):
            self.login("nope", username="bob")
        self.assertEqual(self.login("bob-password-1", username="bob").status_code, 429)
        self.login()
        self.client.post("/api/auth/change-password", json={"current_password": INITIAL, "new_password": NEW})
        reset = self.client.post(f"/api/users/{bob['id']}/reset-password", json={"password": "bob-password-2"})
        self.assertEqual(reset.status_code, 200)
        self.assertEqual(self.login("bob-password-2", username="bob").status_code, 200)


class ExposureHardeningTests(unittest.TestCase):
    def test_openapi_schema_is_off_by_default(self):
        from app.main import app
        if os.environ.get("QNAP_OPENAPI_ENABLED", "").lower() not in {"1", "true", "yes", "on"}:
            self.assertIsNone(app.openapi_url)

    def test_session_cookie_is_secure_behind_https(self):
        response = Response()
        with mock.patch.dict(os.environ, {"QNAP_TRUSTED_PROXIES": "10.0.0.0/8"}):
            auth_api.set_cookie(response, "token", request_from("10.0.0.2", {"X-Forwarded-Proto": "https"}))
        self.assertIn("secure", response.headers["set-cookie"].lower())
        plain = Response()
        auth_api.set_cookie(plain, "token", request_from("192.168.1.5"))
        if not auth_api.settings.cookie_secure:
            self.assertNotIn("; secure", plain.headers["set-cookie"].lower())

    def test_terminal_websocket_refuses_accounts_with_the_initial_password(self):
        source = (ROOT / "app" / "api" / "remote_nodes.py").read_text(encoding="utf-8")
        self.assertIn('user.get("role") != "admin" or user.get("must_change_password")', source)

    def test_frontends_route_forced_password_changes(self):
        app_vue = (ROOT / "frontend" / "src" / "App.vue").read_text(encoding="utf-8")
        self.assertIn("if (user.value?.must_change_password) {\n    openSettings('account')", app_vue)
        self.assertIn("path !== '/api/auth/login'", app_vue)
        shell = (ROOT / "frontend" / "src" / "admin" / "AdminShell.vue").read_text(encoding="utf-8")
        self.assertIn('v-else-if="user.must_change_password"', shell)


if __name__ == "__main__":
    unittest.main()
