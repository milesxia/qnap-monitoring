"""New-version notice: Docker Hub tags compared with the running version."""
from __future__ import annotations

import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import auth as auth_api
from app.api import system as system_api
from app.auth.login_guard import LoginGuard
from app.services import update_check
from app.services.update_check import UpdateChecker, newest, parse_version
from app.storage.app_db import AppDB


class VersionTests(unittest.TestCase):
    def test_versions_order_releases_after_prereleases(self):
        self.assertLess(parse_version("11.0.0-alpha.1"), parse_version("11.0.0-alpha.2"))
        self.assertLess(parse_version("11.0.0-alpha.9"), parse_version("11.0.0-beta.1"))
        self.assertLess(parse_version("11.0.0-rc.3"), parse_version("11.0.0"))
        self.assertLess(parse_version("11.0.0"), parse_version("11.0.10"))
        for junk in ("latest", "v11.0.0", "11.0", "11.0.0-dev", ""):
            self.assertIsNone(parse_version(junk))

    def test_newest_respects_the_release_channel(self):
        tags = ["latest", "10.0.0-alpha.2", "11.0.0-alpha.1", "11.0.0-alpha.3", "11.0.0-beta.1", "garbage"]
        self.assertEqual(newest(tags, "11.0.0-alpha.1"), "11.0.0-beta.1")
        self.assertIsNone(newest(["11.0.0-alpha.1", "latest"], "11.0.0-alpha.1"))
        self.assertIsNone(newest(["11.1.0-alpha.1"], "11.0.0"), "stable installs ignore pre-releases")
        self.assertEqual(newest(["11.0.1", "11.1.0-alpha.1"], "11.0.0"), "11.0.1")


class CheckerTests(unittest.TestCase):
    def test_caches_results_and_errors_and_limits_refreshes(self):
        now = [1000.0]
        calls = []

        def fetch():
            calls.append(now[0])
            return ["11.0.0-alpha.2"]
        checker = UpdateChecker("11.0.0-alpha.1", enabled=True, fetch=fetch, clock=lambda: now[0])
        first = checker.status()
        self.assertEqual((first["latest"], first["update_available"], first["error"]), ("11.0.0-alpha.2", True, None))
        now[0] += 30
        checker.status(refresh=True)
        self.assertEqual(len(calls), 1, "forced refreshes are limited to one a minute")
        now[0] += update_check.CACHE_SECONDS
        checker.status()
        self.assertEqual(len(calls), 2)

        def broken():
            raise urllib.error.URLError("offline")
        offline = UpdateChecker("11.0.0-alpha.1", enabled=True, fetch=broken, clock=lambda: now[0])
        self.assertEqual(offline.status()["error"], "unreachable")
        self.assertFalse(offline.status()["update_available"])

    def test_can_be_turned_off(self):
        with mock.patch.dict(os.environ, {"QNAP_UPDATE_CHECK": "false"}):
            checker = UpdateChecker("11.0.0-alpha.1", fetch=lambda: self.fail("must not fetch"))
        self.assertEqual(checker.status()["enabled"], False)


class EndpointTests(unittest.TestCase):
    def test_only_administrators_can_ask(self):
        with tempfile.TemporaryDirectory() as folder:
            db = AppDB(Path(folder) / "app.db", "lite", "admin", "admin-pass-1234")
            db.set_password(1, "admin-pass-1234", must_change=False)
            viewer = db.create_user("kid", "kid-pass-12345", "viewer")
            db.set_password(viewer["id"], "kid-pass-12345", must_change=False)
            app = FastAPI()
            app.state.app_db = db
            app.state.login_guard = LoginGuard()
            app.state.update_checker = UpdateChecker("11.0.0-alpha.1", enabled=True, fetch=lambda: ["11.0.0-alpha.2"])
            app.include_router(auth_api.router)
            app.include_router(system_api.router)
            with mock.patch.dict(os.environ, {"QNAP_TRUSTED_PROXIES": "none"}):
                for name, password, expected in (("kid", "kid-pass-12345", 403), ("admin", "admin-pass-1234", 200)):
                    with TestClient(app, client=("192.168.1.5", 5000)) as client:
                        client.post("/api/auth/login", json={"username": name, "password": password})
                        response = client.get("/api/system/update-check")
                        self.assertEqual(response.status_code, expected, name)
            self.assertEqual(response.json()["latest"], "11.0.0-alpha.2")


if __name__ == "__main__":
    unittest.main()
