"""Signed-in device management: session details, self-service and admin revocation."""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import auth as auth_api
from app.api import users as users_api
from app.auth.login_guard import LoginGuard
from app.storage.app_db import AppDB

ADMIN_PW = "admin-pass-1234"
ALICE_PW = "alice-pass-1234"
DESKTOP = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/130.0 Safari/537.36"
PHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Version/17.0 Mobile Safari/604.1"


class SessionApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = AppDB(Path(self.tmp.name) / "app.db", "lite", "admin", "initial-pass-123")
        self.db.set_password(1, ADMIN_PW, must_change=False)
        alice = self.db.create_user("alice", ALICE_PW, "viewer")
        self.db.set_password(alice["id"], ALICE_PW, must_change=False)
        self.alice_id = alice["id"]
        app = FastAPI()
        app.state.app_db = self.db
        app.state.login_guard = LoginGuard()
        app.include_router(auth_api.router)
        app.include_router(users_api.router)
        self.app = app
        self.clients = []

    def tearDown(self):
        for client in self.clients:
            client.close()
        self.tmp.cleanup()

    def signed_in(self, username="alice", password=ALICE_PW, agent=DESKTOP):
        client = TestClient(self.app, headers={"User-Agent": agent})
        self.clients.append(client)
        self.assertEqual(client.post("/api/auth/login", json={"username": username, "password": password}).status_code, 200)
        return client

    def sessions(self, client):
        return client.get("/api/auth/sessions").json()["sessions"]

    def test_sessions_record_device_details_and_mark_the_current_one(self):
        laptop = self.signed_in()
        self.signed_in(agent=PHONE)
        listed = self.sessions(laptop)
        self.assertEqual(len(listed), 2)
        self.assertEqual(sum(1 for item in listed if item["current"]), 1)
        self.assertTrue(any("iPhone" in item["user_agent"] for item in listed))
        self.assertTrue(all(item["client_address"] and item["session_id"] for item in listed))
        self.assertNotIn("token_hash", listed[0])

    def test_signing_out_another_device_keeps_this_one(self):
        laptop = self.signed_in()
        phone = self.signed_in(agent=PHONE)
        other = next(item["session_id"] for item in self.sessions(laptop) if not item["current"])
        response = laptop.delete(f"/api/auth/sessions/{other}")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["signed_out"])
        self.assertEqual(phone.get("/api/auth/me").status_code, 401)
        self.assertEqual(laptop.get("/api/auth/me").status_code, 200)

    def test_signing_out_the_current_session_ends_it(self):
        laptop = self.signed_in()
        current = next(item["session_id"] for item in self.sessions(laptop) if item["current"])
        response = laptop.delete(f"/api/auth/sessions/{current}")
        self.assertTrue(response.json()["signed_out"])
        self.assertEqual(laptop.get("/api/auth/me").status_code, 401)

    def test_revoke_others_keeps_only_this_device(self):
        laptop = self.signed_in()
        phone = self.signed_in(agent=PHONE)
        tablet = self.signed_in(agent=PHONE)
        self.assertEqual(laptop.post("/api/auth/sessions/revoke-others").json()["revoked"], 2)
        self.assertEqual(phone.get("/api/auth/me").status_code, 401)
        self.assertEqual(tablet.get("/api/auth/me").status_code, 401)
        self.assertEqual(laptop.get("/api/auth/me").status_code, 200)
        self.assertEqual(laptop.delete("/api/auth/sessions/not-a-session").status_code, 404)

    def test_admin_can_list_and_force_sign_out_a_user(self):
        alice = self.signed_in()
        admin = self.signed_in("admin", ADMIN_PW)
        listed = admin.get(f"/api/users/{self.alice_id}/sessions").json()["sessions"]
        self.assertEqual(len(listed), 1)
        self.assertFalse(listed[0]["current"])
        self.assertEqual(admin.post(f"/api/users/{self.alice_id}/sessions/revoke-all").json()["revoked"], 1)
        self.assertEqual(alice.get("/api/auth/me").status_code, 401)
        self.assertEqual(admin.get("/api/auth/me").status_code, 200)
        viewer = self.signed_in()
        self.assertEqual(viewer.get("/api/users/1/sessions").status_code, 403)
        self.assertEqual(viewer.post("/api/users/1/sessions/revoke-all").status_code, 403)

    def test_sessions_per_user_are_capped(self):
        for _ in range(AppDB.MAX_SESSIONS_PER_USER + 3):
            self.db.create_session(self.alice_id, 3600)
        self.assertEqual(len(self.db.list_sessions(self.alice_id)), AppDB.MAX_SESSIONS_PER_USER)


class MigrationTests(unittest.TestCase):
    def test_existing_sessions_receive_public_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "app.db"
            with sqlite3.connect(path) as conn:
                conn.executescript("""
                    CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                        password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('viewer','operator','admin')),
                        enabled INTEGER NOT NULL DEFAULT 1, must_change_password INTEGER NOT NULL DEFAULT 0,
                        created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, last_login_at INTEGER);
                    CREATE TABLE sessions (token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL, last_seen_at INTEGER NOT NULL);
                    INSERT INTO users(username,password_hash,role,created_at,updated_at) VALUES('old','x','admin',1,1);
                    INSERT INTO sessions VALUES('aaa',1,1,9999999999,1),('bbb',1,1,9999999999,1);
                """)
            db = AppDB(path, "lite", "admin", "initial-pass-123")
            ids = [item["session_id"] for item in db.list_sessions(1)]
            self.assertEqual(len(ids), 2)
            self.assertTrue(all(ids))
            self.assertEqual(len(set(ids)), 2)



class FrontendWiringTests(unittest.TestCase):
    def test_dashboard_account_section_lists_signed_in_devices(self):
        root = Path(__file__).resolve().parents[1] / "frontend" / "src"
        app_vue = (root / "App.vue").read_text(encoding="utf-8")
        self.assertIn("import MySessions from './components/MySessions.vue'", app_vue)
        self.assertIn('<MySessions @signed-out="user = null" />', app_vue)
        users_page = (root / "admin" / "pages" / "UsersPage.vue").read_text(encoding="utf-8")
        self.assertIn("/sessions/revoke-all", users_page)


if __name__ == "__main__":
    unittest.main()
