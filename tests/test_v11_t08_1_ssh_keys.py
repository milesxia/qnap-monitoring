"""Panel-managed SSH keys: the vault and the node API that consumes it."""
from __future__ import annotations

import io
import tempfile
import unittest
import uuid
from pathlib import Path

import paramiko
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import auth as auth_api
from app.api import remote_nodes as remote_api
from app.auth.login_guard import LoginGuard
from app.services.remote_nodes import RemoteNodeManager
from app.services.remote_nodes.keys import AUTHORIZED_KEY_OPTIONS, SSHKeyVault, fingerprint_of
from app.services.remote_nodes.store import RemoteNodeError, RemoteNodeStore
from app.storage.app_db import AppDB


class VaultTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.vault = SSHKeyVault(RemoteNodeStore(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_generated_key_is_ed25519_and_only_public_parts_leave_the_vault(self):
        item = self.vault.generate("NAS", "admin")
        self.assertTrue(item["public_key"].startswith("ssh-ed25519 "))
        self.assertEqual(item["fingerprint"], fingerprint_of(item["public_key"]))
        self.assertIn(AUTHORIZED_KEY_OPTIONS + " " + item["public_key"], item["install_command"])
        self.assertNotIn("PRIVATE KEY", repr(item))
        self.assertNotIn("PRIVATE KEY", repr(self.vault.list()))
        key = paramiko.Ed25519Key.from_private_key(io.StringIO(self.vault.private_key(item["key_id"])))
        self.assertEqual(key.get_base64(), item["public_key"].split()[1])

    def test_private_key_is_encrypted_at_rest(self):
        self.vault.generate("NAS", "admin")
        stored = b"".join(path.read_bytes() for path in (Path(self.tmp.name) / "remote-nodes").iterdir() if path.is_file())
        self.assertNotIn(b"OPENSSH PRIVATE KEY", stored)

    def test_bad_ids_and_names_are_rejected(self):
        for bad in ("", "../etc/passwd", str(uuid.uuid4())):
            with self.assertRaises(RemoteNodeError) as caught:
                self.vault.private_key(bad)
            self.assertEqual(caught.exception.status_code, 404)
        with self.assertRaises(RemoteNodeError):
            self.vault.generate("   ", "admin")

    def test_delete_removes_the_key(self):
        item = self.vault.generate("NAS", "admin")
        self.vault.delete(item["key_id"])
        self.assertEqual(self.vault.list(), [])
        with self.assertRaises(RemoteNodeError):
            self.vault.delete(item["key_id"])


class NodeApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db = AppDB(Path(self.tmp.name) / "app.db", "lite", "admin", "initial-pass-123")
        db.set_password(1, "admin-pass-1234", must_change=False)
        viewer = db.create_user("viewer", "viewer-pass-123", "viewer")
        db.set_password(viewer["id"], "viewer-pass-123", must_change=False)
        app = FastAPI()
        app.state.app_db = db
        app.state.login_guard = LoginGuard()
        app.state.remote_node_manager = RemoteNodeManager(self.tmp.name)
        app.include_router(auth_api.router)
        app.include_router(remote_api.router)
        self.manager = app.state.remote_node_manager
        self.client = TestClient(app)

    def tearDown(self):
        self.client.close()
        self.tmp.cleanup()

    def login(self, username="admin", password="admin-pass-1234"):
        self.assertEqual(self.client.post("/api/auth/login", json={"username": username, "password": password}).status_code, 200)

    def stored(self, node_id):
        return self.manager.store.get_node(node_id, include_secret=True)

    def test_only_admins_manage_keys(self):
        self.login("viewer", "viewer-pass-123")
        self.assertEqual(self.client.get("/api/ssh-keys").status_code, 403)
        self.assertEqual(self.client.post("/api/ssh-keys", json={"name": "x"}).status_code, 403)

    def test_node_created_with_a_managed_key_uses_its_private_key(self):
        self.login()
        key = self.client.post("/api/ssh-keys", json={"name": "NAS key"}).json()
        created = self.client.post("/api/nodes", json={"name": "nas", "host": "192.0.2.10", "username": "admin", "key_id": key["key_id"]})
        self.assertEqual(created.status_code, 200)
        self.assertNotIn("PRIVATE KEY", created.text)
        node_id = created.json()["node_id"]
        self.assertEqual(self.stored(node_id)["auth_method"], "key")
        self.assertEqual(self.stored(node_id)["credentials"]["private_key"], self.manager.ssh_keys.private_key(key["key_id"]))
        self.assertEqual(self.client.delete(f"/api/ssh-keys/{key['key_id']}").status_code, 200)
        self.assertTrue(self.stored(node_id)["credentials"]["private_key"])

    def test_password_node_can_switch_to_a_managed_key(self):
        self.login()
        created = self.client.post("/api/nodes", json={"name": "nas", "host": "192.0.2.11", "username": "admin",
                                                       "auth_method": "password", "password": "ssh-password-1"}).json()
        key = self.client.post("/api/ssh-keys", json={"name": "rotated"}).json()
        updated = self.client.patch(f"/api/nodes/{created['node_id']}", json={"key_id": key["key_id"]})
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(self.stored(created["node_id"])["auth_method"], "key")
        self.assertEqual(self.stored(created["node_id"])["credentials"]["private_key"], self.manager.ssh_keys.private_key(key["key_id"]))

    def test_unknown_key_id_is_refused(self):
        self.login()
        response = self.client.post("/api/nodes", json={"name": "nas", "host": "192.0.2.12", "username": "admin", "key_id": str(uuid.uuid4())})
        self.assertEqual(response.status_code, 404)


if __name__ == "__main__":
    unittest.main()
