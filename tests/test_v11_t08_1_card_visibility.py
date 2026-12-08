"""Per-user navigation card visibility, enforced on every viewer-facing read."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import addressing as addressing_api
from app.api import auth as auth_api
from app.api import display as display_api
from app.api import navigation as navigation_api
from app.auth.login_guard import LoginGuard
from app.storage.app_db import AppDB
from app.storage.navigation_db import NavigationStore

PASSWORDS = {"admin": "admin-pass-1234", "kid": "kid-pass-12345", "parent": "parent-pass-123"}
LAN = ("192.168.1.50", 50000)


class CardVisibilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        path = Path(self.tmp.name) / "app.db"
        self.db = AppDB(path, "lite", "admin", "initial-pass-123")
        self.db.set_password(1, PASSWORDS["admin"], must_change=False)
        self.ids = {"admin": 1}
        for name, role in (("kid", "viewer"), ("parent", "operator")):
            user = self.db.create_user(name, PASSWORDS[name], role)
            self.db.set_password(user["id"], PASSWORDS[name], must_change=False)
            self.ids[name] = user["id"]
        app = FastAPI()
        app.state.app_db = self.db
        app.state.login_guard = LoginGuard()
        app.state.navigation_store = NavigationStore(path)
        app.state.config = SimpleNamespace(app_db=path)  # keeps the address policy store in the temp dir
        for router in (auth_api.router, navigation_api.router, addressing_api.router, display_api.router):
            app.include_router(router)
        self.app = app
        self.env = mock.patch.dict(os.environ, {"QNAP_TRUSTED_PROXIES": "none", "QNAP_DATA_DIR": self.tmp.name})
        self.env.start()
        self.admin = self.signed_in("admin")
        self.everyone = self.card("Jellyfin")
        self.adults = self.card("下载器", [self.ids["parent"]])

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def signed_in(self, name):
        client = TestClient(self.app, client=LAN)
        self.addCleanup(client.close)
        self.assertEqual(client.post("/api/auth/login", json={"username": name, "password": PASSWORDS[name]}).status_code, 200)
        return client

    def card(self, title, allowed=None):
        settings = {"allowed_user_ids": allowed} if allowed is not None else {}
        response = self.admin.post("/api/navigation/cards", json={"title": title, "external_url": "https://example.com", "settings": settings})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["card"]

    def titles(self, client, path="/api/navigation"):
        return sorted(card["title"] for card in client.get(path).json()["cards"])

    def test_restricted_cards_reach_only_listed_users_and_admins(self):
        self.assertEqual(self.titles(self.admin), ["Jellyfin", "下载器"])
        self.assertEqual(self.titles(self.signed_in("parent")), ["Jellyfin", "下载器"])
        kid = self.signed_in("kid")
        self.assertEqual(self.titles(kid), ["Jellyfin"])
        self.assertEqual(self.titles(kid, "/api/navigation/cards"), ["Jellyfin"])

    def test_restricted_card_urls_cannot_be_probed(self):
        kid = self.signed_in("kid")
        self.assertEqual(kid.get(f"/api/navigation/cards/{self.adults['card_id']}/resolved-url").status_code, 404)
        self.assertEqual(kid.get(f"/api/navigation/cards/{self.everyone['card_id']}/resolved-url").status_code, 200)

    def test_clearing_the_list_makes_a_card_public_again(self):
        updated = self.admin.patch(f"/api/navigation/cards/{self.adults['card_id']}", json={"settings": {"allowed_user_ids": []}})
        self.assertNotIn("allowed_user_ids", updated.json()["card"]["settings"])
        self.assertEqual(self.titles(self.signed_in("kid")), ["Jellyfin", "下载器"])

    def test_invalid_lists_are_rejected(self):
        for bad in ("1", [True], [-3], ["2"], list(range(1, 300))):
            response = self.admin.post("/api/navigation/cards", json={"title": "x", "settings": {"allowed_user_ids": bad}})
            self.assertEqual(response.status_code, 422, bad)

    def test_display_screens_bound_to_an_admin_see_only_public_cards(self):
        link = self.admin.post("/api/display-links", json={"name": "客厅", "user_id": 1}).json()
        screen = TestClient(self.app, client=LAN)
        self.addCleanup(screen.close)
        self.assertEqual(screen.post("/api/display/claim", json={"token": link["token"]}).status_code, 200)
        self.assertEqual(self.titles(screen), ["Jellyfin"])


if __name__ == "__main__":
    unittest.main()
