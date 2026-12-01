"""Re-entering the password before the web terminal opens."""
from __future__ import annotations

import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.api import auth as auth_api
from app.api import remote_nodes as remote_api
from app.auth.login_guard import LoginGuard
from app.storage.app_db import AppDB

ADMIN_PW = "admin-pass-1234"


class StepUpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "app.db"
        self.db = AppDB(self.db_path, "lite", "admin", "initial-pass-123")
        self.db.set_password(1, ADMIN_PW, must_change=False)
        app = FastAPI()
        app.state.app_db = self.db
        app.state.login_guard = LoginGuard(account_limit=3, address_limit=50, window=600, base_lock=60)
        app.include_router(auth_api.router)
        app.include_router(remote_api.router)
        self.app = app
        self.client = self.signed_in()

    def tearDown(self):
        self.client.close()
        self.tmp.cleanup()

    def signed_in(self):
        client = TestClient(self.app)
        self.assertEqual(client.post("/api/auth/login", json={"username": "admin", "password": ADMIN_PW}).status_code, 200)
        return client

    def terminal_close_code(self, client=None):
        client = client or self.client
        headers = {"origin": "http://testserver", "cookie": f"qnap_session={client.cookies.get('qnap_session')}"}
        try:
            with client.websocket_connect("/api/nodes/node-1/terminal", headers=headers) as socket:
                socket.receive_text()
        except WebSocketDisconnect as exc:
            return exc.code
        return None

    def test_terminal_refuses_a_session_without_step_up(self):
        self.assertEqual(self.client.get("/api/auth/step-up").json()["elevated"], False)
        self.assertEqual(self.terminal_close_code(), remote_api.TERMINAL_STEP_UP_REQUIRED)

    def test_wrong_passwords_are_refused_and_throttled(self):
        for _ in range(3):
            self.assertEqual(self.client.post("/api/auth/step-up", json={"password": "wrong"}).status_code, 400)
        self.assertEqual(self.client.post("/api/auth/step-up", json={"password": ADMIN_PW}).status_code, 429)

    def test_correct_password_elevates_this_session_for_ten_minutes(self):
        response = self.client.post("/api/auth/step-up", json={"password": ADMIN_PW}).json()
        self.assertTrue(response["elevated"])
        self.assertAlmostEqual(response["expires_at"] - time.time(), auth_api.STEP_UP_SECONDS, delta=5)
        self.assertTrue(self.client.get("/api/auth/step-up").json()["elevated"])
        # Past the step-up gate; without a node manager the terminal then reports "busy".
        self.assertNotEqual(self.terminal_close_code(), remote_api.TERMINAL_STEP_UP_REQUIRED)
        other_device = self.signed_in()
        self.assertFalse(other_device.get("/api/auth/step-up").json()["elevated"])
        self.assertEqual(self.terminal_close_code(other_device), remote_api.TERMINAL_STEP_UP_REQUIRED)
        other_device.close()

    def test_elevation_expires(self):
        self.client.post("/api/auth/step-up", json={"password": ADMIN_PW})
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("UPDATE sessions SET elevated_until=?", (int(time.time()) - 1,))
        self.assertFalse(self.client.get("/api/auth/step-up").json()["elevated"])
        self.assertEqual(self.terminal_close_code(), remote_api.TERMINAL_STEP_UP_REQUIRED)


    def test_terminal_overlay_connects_to_the_registered_websocket(self):
        source = (Path(__file__).resolve().parents[1] / "frontend" / "src" / "admin" / "components" / "TerminalOverlay.vue").read_text(encoding="utf-8")
        self.assertIn("/api/nodes/${encodeURIComponent(props.node.node_id)}/terminal", source)
        self.assertIn("event.code === 4428", source)
        self.assertTrue(any(getattr(route, "path", "") == "/api/nodes/{node_id}/terminal" for route in self.app.routes))


if __name__ == "__main__":
    unittest.main()
