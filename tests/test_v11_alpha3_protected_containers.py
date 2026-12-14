"""Protected containers exist only for administrators."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import auth as auth_api
from app.api import compose as compose_api
from app.api import docker as docker_api
from app.auth.login_guard import LoginGuard
from app.services import protected_containers
from app.storage.app_db import AppDB

PASSWORDS = {"admin": "admin-pass-1234", "ops": "ops-pass-123456"}
LAN = ("192.168.1.50", 50000)
SECRET_ID = "a" * 64
PUBLIC_ID = "b" * 64


class FakeEngine:
    enabled = True
    mutations_enabled = True

    def list_containers(self, limit=100):
        return {"items": [
            {"id": SECRET_ID, "names": ["vaultwarden"], "state": "running"},
            {"id": PUBLIC_ID, "names": ["jellyfin"], "state": "running"},
        ], "truncated": False}

    def inspect_container(self, ref):
        return {"id": SECRET_ID if ref.startswith("a") or ref == "vaultwarden" else PUBLIC_ID, "name": "x"}

    def container_logs(self, ref, tail, timestamps):
        return {"logs": "secret"}


class FakeDiscovery:
    def discover(self, engine=None, force=False):
        return {"projects": [
            {"project_name": "vault", "containers": [{"name": "vaultwarden", "state": "running"}], "container_count": 1, "running_count": 1},
            {"project_name": "media", "containers": [{"name": "jellyfin", "state": "running"}, {"name": "vaultwarden", "state": "running"}], "container_count": 2, "running_count": 2},
        ]}


class ProtectedContainerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        path = Path(self.tmp.name) / "app.db"
        self.db = AppDB(path, "lite", "admin", "initial-pass-123")
        self.db.set_password(1, PASSWORDS["admin"], must_change=False)
        user = self.db.create_user("ops", PASSWORDS["ops"], "operator")
        self.db.set_password(user["id"], PASSWORDS["ops"], must_change=False)
        app = FastAPI()
        app.state.app_db = self.db
        app.state.login_guard = LoginGuard()
        app.state.docker_engine = FakeEngine()
        app.state.compose_discovery = FakeDiscovery()
        for router in (auth_api.router, docker_api.router, compose_api.router):
            app.include_router(router)
        self.app = app
        self.env = mock.patch.dict(os.environ, {"QNAP_TRUSTED_PROXIES": "none", "QNAP_DATA_DIR": self.tmp.name})
        self.env.start()
        protected_containers.invalidate()
        self.admin = self.signed_in("admin")
        self.ops = self.signed_in("ops")

    def tearDown(self):
        self.env.stop()
        protected_containers.invalidate()
        self.tmp.cleanup()

    def signed_in(self, name):
        client = TestClient(self.app, client=LAN)
        self.addCleanup(client.close)
        self.assertEqual(client.post("/api/auth/login", json={"username": name, "password": PASSWORDS[name]}).status_code, 200)
        return client

    def names(self, client):
        return [item["names"][0] for item in client.get("/api/docker/containers").json()["items"]]

    def test_only_admins_see_or_reach_protected_containers(self):
        self.assertEqual(self.ops.put("/api/docker/protected", json={"names": ["vaultwarden"]}).status_code, 403)
        response = self.admin.put("/api/docker/protected", json={"names": ["vaultwarden", "bad name!"]})
        self.assertEqual(response.json()["names"], ["vaultwarden"])

        self.assertEqual(self.names(self.ops), ["jellyfin"])
        admin_items = self.admin.get("/api/docker/containers").json()["items"]
        self.assertEqual({item["names"][0]: item["protected"] for item in admin_items}, {"vaultwarden": True, "jellyfin": False})

        for path in (f"/api/docker/containers/{SECRET_ID}", f"/api/docker/containers/{SECRET_ID[:12]}/logs", "/api/docker/containers/vaultwarden"):
            self.assertEqual(self.ops.get(path).status_code, 404, path)
        self.assertEqual(self.ops.post(f"/api/docker/containers/{SECRET_ID[:12]}/stop").status_code, 404)
        self.assertEqual(self.admin.get(f"/api/docker/containers/{SECRET_ID[:12]}/logs").status_code, 200)

    def test_compose_listing_drops_protected_containers_for_operators(self):
        self.admin.put("/api/docker/protected", json={"names": ["vaultwarden"]})
        projects = {item["project_name"]: item for item in self.ops.get("/api/compose/projects").json()["projects"]}
        self.assertNotIn("vault", projects)
        self.assertEqual([item["name"] for item in projects["media"]["containers"]], ["jellyfin"])
        self.assertEqual(projects["media"]["container_count"], 1)
        self.assertEqual(len(self.admin.get("/api/compose/projects").json()["projects"]), 2)


if __name__ == "__main__":
    unittest.main()
