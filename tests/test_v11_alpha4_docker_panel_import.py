"""Docker-Panel 2.x backups (format 4), including v2.3.5, and the optional import
of their accounts and keys."""
from __future__ import annotations

import base64
import json
import tempfile
import unittest
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import auth as auth_api
from app.api import security_center as security_api
from app.services.security_center.common import digest
from app.services.security_center.parsers import parse_upload
from app.services.security_center.runtime import SecurityCenter
from app.storage.address_policy_db import AddressPolicyStore
from app.storage.app_db import AppDB
from app.storage.navigation_db import NavigationStore

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAYAAABytg0kAAAAEUlEQVR4nGP4z8DwH4QZYAwAR8oH+WdZbrcAAAAASUVORK5CYII=")
BIG_PNG = b"\x89PNG\r\n\x1a\n" + b"x" * (600 * 1024)


def backup(version="v2.3.5", schema=4):
    """Shaped like a real Docker-Panel v2.3.5 export (all values made up)."""
    return {
        "app": "Docker-Panel", "version": version, "schemaVersion": schema, "exportedAt": "2026-12-14T05:57:27.941Z",
        "data": {
            "settings": {"pageTitle": "Docker-Panel", "slogan": "TS-673a", "backgroundUrl": "/uploads/backgrounds/desktop/bg.jpg",
                         "cardOpacity": 0.48, "cardRadius": 14, "iconShape": "circle", "autoDiscover": True},
            "groups": [
                {"id": "g-empty-layout", "name": "常用", "groupType": "normal", "sortOrder": 0, "layoutJson": "{}", "icon": "",
                 "shortcuts": [
                     {"id": "c-emby", "name": "Emby", "cardType": "integration", "integrationType": "emby", "integrationId": "i-emby",
                      "internalUrl": "http://192.168.2.210:8096", "externalUrl": "https://emby.example.test", "icon": "/uploads/icons/emby.png",
                      "sortOrder": 0, "isVisible": True, "desktopVisible": True, "mobileVisible": True},
                     {"id": "c-token", "name": "Portal", "cardType": "website",
                      "internalUrl": "https://portal.example.test/app?token=SECRET-IN-URL&tab=1#/home",
                      "externalUrl": "", "icon": "/uploads/icons/big.png", "sortOrder": 1},
                 ]},
            ],
            "integrations": [
                {"id": "i-emby", "type": "emby", "name": "Emby", "baseUrl": "http://192.168.2.210:8096", "apiKey": "EMBY-API-KEY", "enabled": True},
                {"id": "i-tr", "type": "transmission", "name": "Transmission", "baseUrl": "http://192.168.2.210:9091",
                 "username": "admin", "password": "TR-PASSWORD", "enabled": True},
                {"id": "i-unknown", "type": "something", "name": "Other", "baseUrl": "http://192.168.2.210:1", "apiKey": "X", "enabled": True},
            ],
            "notifications": [{"id": "n1", "type": "wecom", "enabled": True, "rules": []}],
            "nodes": [], "agentCredentials": [],
            "luckyIntegrations": [{"id": "l1", "name": "Lucky", "baseUrl": "http://192.168.2.210:16601", "enabled": True, "openToken": "LUCKY-TOKEN"}],
        },
        "uploads": [
            {"path": "icons/emby.png", "contentBase64": base64.b64encode(PNG).decode()},
            {"path": "icons/big.png", "contentBase64": base64.b64encode(BIG_PNG).decode()},
            {"path": "backgrounds/desktop/bg.jpg", "contentBase64": base64.b64encode(b"\xff\xd8\xffjpeg").decode()},
        ],
    }


class ParserTests(unittest.TestCase):
    def test_v2_3_5_is_recognized_without_noise(self):
        parsed = parse_upload("docker-panel-backup.json", json.dumps(backup()).encode())
        self.assertTrue(parsed["supported"], parsed.get("unsupported_reason"))
        doc = parsed["documents"][0]
        self.assertEqual(doc["source_namespace"], "docker-panel:schema4")
        codes = {item["code"] for item in parsed["warnings"]}
        self.assertNotIn("docker_panel.layout_version", codes, "an empty layout is not a problem")
        by_title = {card["title"]: card for card in doc["cards"]}
        self.assertEqual(by_title["Portal"]["internal_url"], "https://portal.example.test/app?tab=1#/home")
        self.assertNotIn("SECRET-IN-URL", json.dumps({k: v for k, v in doc.items() if k != "private_credentials"}))
        removed = next(item for item in parsed["warnings"] if item["code"] == "docker_panel.url_secret_removed")
        self.assertEqual(removed["cards"], ["Portal"])
        big = next(item for item in parsed["warnings"] if item["code"] == "docker_panel.icon_size_skipped")
        self.assertEqual(big["cards"], ["Portal"])
        private = doc["private_credentials"]
        self.assertEqual({item["provider_id"] for item in private["integrations"]}, {"emby", "transmission"})
        self.assertEqual(private["lucky"][0]["token"], "LUCKY-TOKEN")
        self.assertEqual(doc["source_profile"]["summary"]["credentials_available"], 3)

    def test_other_versions_and_formats(self):
        for version in ("v2.0", "2.4.1", "v2.3.5-beta.1"):
            self.assertTrue(parse_upload("b.json", json.dumps(backup(version)).encode())["supported"], version)
        for version, schema in (("v3.0.0", 4), ("v1.9.0", 4), ("v2.3.5", 5)):
            parsed = parse_upload("b.json", json.dumps(backup(version, schema)).encode())
            self.assertFalse(parsed["supported"], version)
            self.assertEqual(parsed["format"], "docker-panel.backup")


class FakeIntegrations:
    def __init__(self):
        self.instances = []

    def list_instances(self):
        return list(self.instances)

    def create_instance(self, body):
        item = {"instance_id": f"inst-{len(self.instances) + 1}", "provider_id": body["provider_id"], "name": body["name"],
                "base_url": body["base_url"], "credentials": body["credentials"]}
        self.instances.append(item)
        return item


class ImportFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)
        self.db = AppDB(self.data / "app.db", "lite", "admin", "initial-pass-123")
        self.db.set_password(1, "admin-pass-1234", must_change=False)
        self.navigation = NavigationStore(self.data / "app.db")
        app = FastAPI()
        app.state.app_db = self.db
        center = SecurityCenter(self.data, self.data / "app.db")
        center.attach_imports()
        app.state.security_center = center
        self.center = center
        self.integrations = FakeIntegrations()
        app.state.integration_manager = self.integrations
        self.address = AddressPolicyStore(self.data / "app.db")
        app.state.address_policy_store = self.address
        from app.auth.login_guard import LoginGuard
        app.state.login_guard = LoginGuard()
        app.include_router(auth_api.router)
        app.include_router(security_api.router)
        self.client = TestClient(app)
        self.assertEqual(self.client.post("/api/auth/login", json={"username": "admin", "password": "admin-pass-1234"}).status_code, 200)

    def tearDown(self):
        self.client.close()
        self.tmp.cleanup()

    def preview(self, content):
        batch = self.client.post("/api/security/imports/batches").json()
        uploaded = self.client.post(f"/api/security/imports/batches/{batch['batch_id']}/files", params={"filename": "dp.json"},
                                    content=content, headers={"Content-Type": "application/octet-stream"})
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        self.assertNotIn("EMBY-API-KEY", uploaded.text)
        response = self.client.post(f"/api/security/imports/batches/{batch['batch_id']}/preview", json={"decisions": {}})
        self.assertEqual(response.status_code, 200, response.text)
        for secret in ("EMBY-API-KEY", "TR-PASSWORD", "LUCKY-TOKEN", "SECRET-IN-URL"):
            self.assertNotIn(secret, response.text)
        return batch["batch_id"], response.json()

    def commit(self, body, **extra):
        return self.client.post(f"/api/security/imports/previews/{body['preview_id']}/commit",
                                json={"preview_digest": body["preview_digest"], "confirmation": body["confirmation"], **extra})

    def staged_text(self, batch_id):
        store = self.center.store
        with store.connection() as c:
            rows = c.execute("SELECT document_encrypted FROM sc_files WHERE batch_id=?", (batch_id,)).fetchall()
        self.assertTrue(rows)
        return json.dumps([store.vault.open(row[0]) for row in rows], ensure_ascii=False, default=str)

    def test_accounts_and_keys_imported_when_asked(self):
        batch_id, body = self.preview(json.dumps(backup()).encode())
        response = self.commit(body, import_credentials=True)
        self.assertEqual(response.status_code, 200, response.text)
        for secret in ("EMBY-API-KEY", "TR-PASSWORD", "LUCKY-TOKEN"):
            self.assertNotIn(secret, response.text)
        credentials = response.json()["credentials"]
        self.assertEqual(sorted(item["name"] for item in credentials["integrations_created"]), ["Emby", "Transmission"])
        self.assertEqual(credentials["lucky"], {"status": "configured"})
        self.assertEqual(credentials["cards_bound"], 1)
        emby = next(item for item in self.integrations.instances if item["provider_id"] == "emby")
        self.assertEqual(emby["credentials"], {"api_key": "EMBY-API-KEY"})
        card = next(item for item in self.navigation.list_cards(True) if item["title"] == "Emby")
        self.assertEqual(card["settings"].get("integration_instance_id"), emby["instance_id"])
        self.assertEqual(self.address.get_lucky_token("local"), "LUCKY-TOKEN")
        self.assertNotIn("EMBY-API-KEY", self.staged_text(batch_id), "credentials are used once and removed")

        # A second import of the same backup reuses the services instead of duplicating them.
        _, again = self.preview(json.dumps(backup()).encode())
        second = self.commit(again, import_credentials=True).json()["credentials"]
        self.assertEqual(second["integrations_created"], [])
        self.assertEqual(len(second["integrations_reused"]), 2)
        self.assertEqual(second["lucky"]["status"], "kept")

    def test_without_the_option_nothing_secret_is_kept(self):
        batch_id, body = self.preview(json.dumps(backup()).encode())
        response = self.commit(body)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn("credentials", response.json())
        self.assertEqual(self.integrations.instances, [])
        self.assertIsNone(self.address.get_lucky_token("local"))
        self.assertNotIn("EMBY-API-KEY", self.staged_text(batch_id))

    def test_unreadable_icon_does_not_block_the_import(self):
        broken = backup()
        broken["uploads"][0]["contentBase64"] = base64.b64encode(b"\x89PNG\r\n\x1a\nnot-really-a-png").decode()
        _, body = self.preview(json.dumps(broken).encode())
        self.assertIn("icon_skipped", {item["code"] for item in body["warnings"]})
        self.assertEqual(self.commit(body).status_code, 200)

    def test_old_namespace_is_rekeyed(self):
        _, body = self.preview(json.dumps(backup()).encode())
        self.commit(body)
        import sqlite3
        with sqlite3.connect(self.data / "app.db") as c:
            c.execute("UPDATE security_import_sources SET source_namespace='docker-panel:v2.3.1:schema4', source_key='legacy-'||source_id")
        self.center.imports._schema_ready = False
        _, again = self.preview(json.dumps(backup()).encode())
        self.assertEqual(again["summary"]["new"], 0, "the same cards are recognized after the re-key")
        with sqlite3.connect(self.data / "app.db") as c:
            keys = {row[0] for row in c.execute("SELECT source_key FROM security_import_sources")}
        self.assertIn(digest(["docker-panel:schema4", "c-emby"]), keys)


if __name__ == "__main__":
    unittest.main()
