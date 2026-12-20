from __future__ import annotations

import base64
import json
import unittest

from app.services.security_center.parsers import parse_upload
from app.services.integration_engine.catalog import get_provider


class DockerPanelInteropTests(unittest.TestCase):
    def fixture(self, schema=4):
        png = b"\x89PNG\r\n\x1a\n" + b"fixture-image-bytes"
        return {
            "app": "Docker-Panel", "version": "v2.3.1", "schemaVersion": schema,
            "exportedAt": "2026-11-27T00:00:00Z",
            "data": {
                "settings": {"adminTheme": "glass", "backgroundBlur": 8, "backgroundUrl": "/uploads/backgrounds/desktop/bg.jpg"},
                "groups": [{"id": "group-1", "name": "媒体", "groupType": "manual", "sortOrder": 1,
                            "layoutJson": json.dumps({"version": 1, "profiles": [{"device": "desktop", "columns": 4,
                                "items": [{"id": "card-1", "x": 1, "y": 2, "w": 2, "h": 3}]}]}),
                            "shortcuts": [{"id": "card-1", "name": "Emby", "cardType": "integration", "integrationType": "emby",
                                "integrationId": "int-1", "nodeId": "source-local", "containerId": "source-container",
                                "containerName": "emby", "containerIdentity": "sha256:source", "image": "emby/embyserver:latest",
                                "icon": "/uploads/icons/emby.png", "internalUrl": "http://emby:8096", "externalUrl": "https://media.example.test",
                                "externalUrlSource": "manual", "luckyBindingJson": "{}", "monitorWidgetsJson": "[]",
                                "desktopVisible": True, "mobileVisible": False, "isVisible": True, "isManuallyHidden": False,
                                "sortOrder": 0, "openMode": "newTab", "urlMode": "auto", "isAutoDiscovered": True,
                                "userEdited": False, "isPinned": True}]}],
                "integrations": [{"id": "int-1", "type": "emby", "name": "Emby", "baseUrl": "http://emby:8096",
                                  "externalUrl": "https://media.example.test", "username": "user", "password": "DO_NOT_IMPORT_PASSWORD",
                                  "apiKey": "DO_NOT_IMPORT_API_KEY", "enabled": True}],
                "notifications": [{"id": "n-1", "type": "telegram", "enabled": True, "recipient": "123", "rules": []}],
                "nodes": [{"id": "source-local", "name": "Source NAS", "kind": "local", "status": "online"}],
                "agentCredentials": [],
                "luckyIntegrations": [{"id": "l-1", "name": "Lucky", "baseUrl": "http://lucky:16601", "enabled": True, "openToken": "DO_NOT_IMPORT_TOKEN"}],
            },
            "uploads": [
                {"path": "icons/emby.png", "contentBase64": base64.b64encode(png).decode()},
                {"path": "backgrounds/desktop/bg.jpg", "contentBase64": base64.b64encode(b"\xff\xd8\xfffake-jpeg").decode()},
            ],
        }

    def test_schema4_backup_parses_and_maps_layout(self):
        parsed = parse_upload("docker-panel-backup.json", json.dumps(self.fixture()).encode())
        self.assertTrue(parsed["supported"])
        self.assertEqual(parsed["format"], "docker-panel.backup.schema4")
        doc = parsed["documents"][0]
        self.assertEqual(len(doc["groups"]), 1)
        self.assertEqual(len(doc["cards"]), 1)
        self.assertEqual(doc["cards"][0]["desktop_layout"]["x"], 1)
        self.assertFalse(doc["cards"][0]["mobile_layout"]["visible"])
        self.assertEqual(doc["source_profile"]["summary"]["integrations"], 1)
        self.assertEqual(len(doc["source_assets"]), 1)

    def test_credentials_are_only_in_the_private_section(self):
        # The staged document is sealed in the import vault; credentials sit only under
        # private_credentials, which never reaches a preview or plan.
        parsed = parse_upload("docker-panel-backup.json", json.dumps(self.fixture()).encode())
        private = parsed["documents"][0].pop("private_credentials")
        self.assertIn("DO_NOT_IMPORT_API_KEY", json.dumps(private))
        serialized = json.dumps(parsed, ensure_ascii=False)
        self.assertNotIn("DO_NOT_IMPORT_PASSWORD", serialized)
        self.assertNotIn("DO_NOT_IMPORT_API_KEY", serialized)
        self.assertNotIn("DO_NOT_IMPORT_TOKEN", serialized)
        self.assertIn("credentials_present", serialized)

    def test_unsupported_schema_is_reported_not_guessed(self):
        parsed = parse_upload("docker-panel-backup.json", json.dumps(self.fixture(schema=5)).encode())
        self.assertFalse(parsed["supported"])
        self.assertIn("only format 4", parsed["unsupported_reason"])

    def test_docker_panel_provider_is_health_only(self):
        provider = get_provider("docker_panel")
        self.assertEqual(provider.adapter, "health")
        self.assertEqual(provider.capability_level, "health")
        self.assertEqual(provider.actions, ())
        self.assertIsNone(provider.default_port)


if __name__ == "__main__":
    unittest.main()
