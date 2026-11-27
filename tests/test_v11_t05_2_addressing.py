from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from contextlib import closing
from unittest.mock import patch

PAYLOAD_ROOT = Path(__file__).resolve().parents[1]
FIXTURE_ROOT = PAYLOAD_ROOT / "tests" / "fixtures"
import importlib.util
import sys
import warnings
warnings.filterwarnings("ignore", category=ResourceWarning)
repo_root = Path.cwd()
if (repo_root / "app" / "storage" / "navigation_db.py").is_file():
    sys.path.insert(0, str(repo_root))
sys.path.insert(1 if sys.path and sys.path[0] == str(repo_root) else 0, str(PAYLOAD_ROOT))
if not (repo_root / "app" / "storage" / "navigation_db.py").is_file():
    fixture = PAYLOAD_ROOT / "tests" / "fixtures" / "app" / "storage" / "navigation_db.py"
    spec = importlib.util.spec_from_file_location("app.storage.navigation_db", fixture)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    import app
    app.__path__.append(str(FIXTURE_ROOT / "app"))

from app.services.address_policy import AddressPolicyService, LuckyClient, LuckyClientError, _domain_url
from app.storage.address_policy_db import AddressPolicyError, AddressPolicyStore
from app.storage.navigation_db import NavigationStore


class AddressPolicyStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "app.db"
        self.store = AddressPolicyStore(self.db, key_material="unit-test-key-material")

    def tearDown(self):
        self.temp.cleanup()

    def test_schema_is_idempotent_and_additive(self):
        self.store.initialize()
        self.store.initialize()
        with closing(sqlite3.connect(self.db)) as conn:
            version = conn.execute("SELECT version FROM navigation_address_schema_version WHERE singleton=1").fetchone()[0]
        self.assertEqual(version, 1)

    def test_default_policy_is_safe_and_secret_free(self):
        policy = self.store.get_policy()
        self.assertEqual(policy["mode"], "auto")
        self.assertEqual(policy["internal_cidrs"], [])
        self.assertFalse(policy["lucky_token_configured"])
        self.assertNotIn("lucky_token", policy)

    def test_policy_update_encrypts_token_and_never_returns_it(self):
        token = "lucky-opentoken-secret-value"
        policy = self.store.update_policy("local", {
            "mode": "auto",
            "internal_host": "192.168.10.2",
            "internal_cidrs": ["192.168.10.0/24", "10.0.0.0/8"],
            "trusted_proxy_cidrs": ["192.168.10.1/32"],
            "external_base_url": "https://nas.example.com:8443/portal",
            "lucky_enabled": True,
            "lucky_base_url": "http://192.168.10.3:16601",
            "lucky_token": token,
        })
        self.assertTrue(policy["lucky_token_configured"])
        self.assertNotIn(token, json.dumps(policy))
        self.assertEqual(self.store.get_lucky_token(), token)
        with closing(sqlite3.connect(self.db)) as conn:
            encrypted = conn.execute("SELECT lucky_token_enc FROM navigation_address_policies WHERE node_id='local'").fetchone()[0]
        self.assertNotIn(token, encrypted)
        self.assertEqual(policy["internal_host"], "192.168.10.2")
        self.assertEqual(policy["external_base_url"], "https://nas.example.com:8443/portal")

    def test_token_omission_preserves_existing_token_and_clear_is_explicit(self):
        self.store.update_policy("local", {"lucky_token": "keep-me"})
        self.store.update_policy("local", {"mode": "internal"})
        self.assertEqual(self.store.get_lucky_token(), "keep-me")
        policy = self.store.update_policy("local", {"clear_lucky_token": True})
        self.assertFalse(policy["lucky_token_configured"])
        self.assertIsNone(self.store.get_lucky_token())

    def test_invalid_policy_values_are_rejected(self):
        cases = [
            ({"mode": "random"}, "invalid_address_mode"),
            ({"internal_scheme": "ftp"}, "invalid_internal_scheme"),
            ({"internal_host": "http://nas.local/path"}, "invalid_internal_host"),
            ({"internal_cidrs": ["not-a-cidr"]}, "invalid_internal_cidrs"),
            ({"trusted_proxy_cidrs": ["999.1.1.1/24"]}, "invalid_trusted_proxy_cidrs"),
            ({"external_base_url": "javascript:alert(1)"}, "invalid_external_base_url"),
            ({"lucky_base_url": "http://user:pass@nas.local:16601"}, "invalid_lucky_base_url"),
            ({"lucky_base_url": "https://nas.local:0"}, "invalid_lucky_base_url"),
            ({"lucky_base_url": "http://public.example.com:16601"}, "lucky_https_required"),
            ({"external_base_url": "https://nas.example.com:0"}, "invalid_external_base_url"),
            ({"lucky_sync_interval_seconds": 10}, "invalid_lucky_sync_interval"),
            ({"lucky_token": "x" * 4097}, "invalid_lucky_token"),
        ]
        for payload, code in cases:
            with self.subTest(code=code), self.assertRaises(AddressPolicyError) as ctx:
                self.store.update_policy("local", payload)
            self.assertEqual(ctx.exception.code, code)

    def test_only_local_node_is_supported_until_agent_exists(self):
        with self.assertRaises(AddressPolicyError) as ctx:
            self.store.get_policy("remote-1")
        self.assertEqual(ctx.exception.code, "unsupported_address_node")

    def test_lucky_sync_claim_is_rate_limited(self):
        self.store.update_policy("local", {"lucky_enabled": True, "lucky_base_url": "http://192.168.1.2:16601", "lucky_token": "token"})
        self.store.claim_sync()
        with self.assertRaises(AddressPolicyError) as ctx:
            self.store.claim_sync()
        self.assertEqual(ctx.exception.code, "lucky_sync_rate_limited")
        self.assertGreaterEqual(ctx.exception.details["retry_after"], 1)

    def test_key_file_is_created_with_private_permissions(self):
        key_path = Path(self.temp.name) / "private" / "navigation.key"
        key_db = Path(self.temp.name) / "key-file.db"
        store = AddressPolicyStore(key_db, key_path=key_path)
        self.assertTrue(key_path.is_file())
        self.assertEqual(key_path.stat().st_mode & 0o777, 0o600)
        store.update_policy("local", {"lucky_token": "persisted-token"})
        second = AddressPolicyStore(key_db, key_path=key_path)
        self.assertEqual(second.get_lucky_token(), "persisted-token")

    def test_symlink_key_file_is_rejected(self):
        target = Path(self.temp.name) / "target.key"
        target.write_bytes(b"not-a-key")
        key_path = Path(self.temp.name) / "navigation.key"
        key_path.symlink_to(target)
        with self.assertRaises(AddressPolicyError) as ctx:
            AddressPolicyStore(self.db, key_path=key_path)
        self.assertEqual(ctx.exception.code, "unsafe_encryption_key_file")


class LuckyClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.requests: list[tuple[str, str]] = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                auth = self.headers.get("Authorization", "")
                LuckyClientTests.requests.append((self.path, auth))
                if self.path == "/api/test":
                    body = {"ret": 0}
                elif self.path == "/api/reverseproxyrules":
                    body = {"ret": 0, "data": {"ReverseProxyRuleList": [{
                        "RuleKey": "rule-1", "RuleName": "Media", "Enable": True,
                        "ListenPort": 443, "EnableTLS": True,
                        "ProxyList": [{"Key": "proxy-1", "Enable": True, "Domains": ["media.example.com"]}],
                    }]}}
                elif self.path == "/api/expired":
                    body = {"ret": -1, "msg": "login expired"}
                else:
                    body = {"ret": 0, "data": []}
                encoded = json.dumps(body).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def log_message(self, *args):
                return

        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def test_lucky_test_and_reverse_proxy_rules_use_raw_authorization_token(self):
        self.requests.clear()
        client = LuckyClient(self.base_url, "opentoken-jwt")
        self.assertTrue(client.test()["ok"])
        rules = client.fetch_rules()
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0]["url"], "https://media.example.com")
        self.assertEqual(self.requests[0], ("/api/test", "opentoken-jwt"))
        self.assertEqual(self.requests[1], ("/api/reverseproxyrules", "opentoken-jwt"))

    def test_lucky_empty_rule_inventory_is_valid(self):
        client = LuckyClient(self.base_url, "opentoken-jwt")
        with patch.object(client, "_get_json", return_value={"ret": 0, "data": []}):
            self.assertEqual(client.fetch_rules(), [])

    def test_unknown_empty_list_is_not_mistaken_for_empty_rule_inventory(self):
        client = LuckyClient(self.base_url, "opentoken-jwt")
        with patch.object(client, "_get_json", return_value={"ret": 0, "data": {"unexpected": []}}):
            with self.assertRaises(LuckyClientError) as ctx:
                client.fetch_rules()
        self.assertEqual(ctx.exception.code, "lucky_reverse_proxy_rules_shape_unknown")

    def test_lucky_expired_token_response_is_classified_as_auth_failure(self):
        client = LuckyClient(self.base_url, "opentoken-jwt")
        with self.assertRaises(LuckyClientError) as ctx:
            client._get_json("/api/expired")
        self.assertEqual(ctx.exception.code, "lucky_auth_failed")
        self.assertEqual(ctx.exception.status_code, 401)

    def test_lucky_domain_port_is_preserved_when_non_default(self):
        parsed = _domain_url("media.example.com", True, 9443)
        self.assertEqual(parsed[1], "https://media.example.com:9443")

    def test_lucky_http_default_port_is_omitted(self):
        parsed = _domain_url("media.example.com", False, 80)
        self.assertEqual(parsed[1], "http://media.example.com")

    def test_invalid_lucky_domains_are_ignored(self):
        self.assertIsNone(_domain_url("javascript:alert(1)", True, 443))
        self.assertIsNone(_domain_url("user@host.example", True, 443))
        self.assertIsNone(_domain_url("host.example/path", True, 443))


class AddressPolicyServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        db_path = Path(self.temp.name) / "app.db"
        self.policy_store = AddressPolicyStore(db_path, key_material="service-test-key")
        self.navigation = NavigationStore(db_path)
        self.service = AddressPolicyService(self.policy_store, self.navigation)

    def tearDown(self):
        self.temp.cleanup()

    class Engine:
        def __init__(self, items):
            self.items = items

        def list_containers(self, limit=200):
            return {"items": self.items[:limit], "count": len(self.items), "limit": limit, "truncated": False}

    def _start_lucky_server(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/api/test":
                    body = {"ret": 0}
                elif self.path == "/api/reverseproxyrules":
                    body = {"ret": 0, "data": [{
                        "RuleKey": "r1", "RuleName": "Web", "Enable": True, "ListenPort": 443, "EnableTLS": True,
                        "ProxyList": [{"Key": "p1", "Enable": True, "Domains": ["web.example.com"]}],
                    }]}
                else:
                    body = {"ret": 0}
                raw = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args):
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        return server, thread, f"http://127.0.0.1:{server.server_port}"

    def test_lucky_sync_preview_does_not_change_card(self):
        server, thread, base = self._start_lucky_server()
        try:
            self.policy_store.update_policy("local", {"lucky_enabled": True, "lucky_base_url": base, "lucky_token": "secret"})
            card = self.navigation.create_card({"title": "Web", "external_url": None})
            self.policy_store.set_mapping(card["card_id"], "r1", "p1", "web.example.com")
            result = self.service.sync_lucky(apply=False)
            self.assertEqual(result["updates_proposed"], 1)
            self.assertEqual(self.navigation.get_card(card["card_id"])["external_url"], None)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_lucky_sync_applies_only_mapped_cards_and_preserves_manual_external_url(self):
        server, thread, base = self._start_lucky_server()
        try:
            self.policy_store.update_policy("local", {"lucky_enabled": True, "lucky_base_url": base, "lucky_token": "secret"})
            mapped = self.navigation.create_card({"title": "Mapped"})
            manual = self.navigation.create_card({"title": "Manual", "external_url": "https://manual.example.com", "url_source": "manual"})
            locked = self.navigation.create_card({"title": "Locked", "manual_lock": True})
            self.policy_store.set_mapping(mapped["card_id"], "r1", "p1", "web.example.com")
            self.policy_store.set_mapping(manual["card_id"], "r1", "p1", "web.example.com")
            self.policy_store.set_mapping(locked["card_id"], "r1", "p1", "web.example.com")
            result = self.service.sync_lucky(apply=True)
            self.assertEqual(result["updated"], 1)
            self.assertEqual(result["skipped_manual"], 2)
            self.assertEqual(self.navigation.get_card(mapped["card_id"])["external_url"], "https://web.example.com")
            self.assertEqual(self.navigation.get_card(manual["card_id"])["external_url"], "https://manual.example.com")
            self.assertIsNone(self.navigation.get_card(locked["card_id"])["external_url"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_internal_url_refresh_requires_explicit_web_label_and_unambiguous_port(self):
        self.policy_store.update_policy("local", {"internal_host": "192.168.10.2", "internal_scheme": "http"})
        good_id = "a" * 64
        ambiguous_id = "b" * 64
        no_web_id = "c" * 64
        good = self.navigation.create_card({"title": "Good", "card_type": "container", "container_id": good_id})
        ambiguous = self.navigation.create_card({"title": "Ambiguous", "card_type": "container", "container_id": ambiguous_id})
        no_web = self.navigation.create_card({"title": "No Web", "card_type": "container", "container_id": no_web_id})
        engine = self.Engine([
            {"id": good_id, "labels": {"qnap.monitoring.web": "true"}, "ports": [{"PublicPort": 18080, "PrivatePort": 8080, "Type": "tcp"}]},
            {"id": ambiguous_id, "labels": {"qnap.monitoring.web": "true"}, "ports": [{"PublicPort": 18081, "Type": "tcp"}, {"PublicPort": 18082, "Type": "tcp"}]},
            {"id": no_web_id, "labels": {}, "ports": [{"PublicPort": 18083, "Type": "tcp"}]},
        ])
        preview = self.service.refresh_internal_urls(engine, apply=False)
        self.assertEqual(preview["updates_proposed"], 1)
        self.assertEqual(self.navigation.get_card(good["card_id"])["internal_url"], None)
        applied = self.service.refresh_internal_urls(engine, apply=True)
        self.assertEqual(applied["updated"], 1)
        self.assertEqual(self.navigation.get_card(good["card_id"])["internal_url"], "http://192.168.10.2:18080")
        self.assertIsNone(self.navigation.get_card(ambiguous["card_id"])["internal_url"])
        self.assertIsNone(self.navigation.get_card(no_web["card_id"])["internal_url"])

    def test_internal_port_label_resolves_multiple_published_ports(self):
        self.policy_store.update_policy("local", {"internal_host": "nas.local"})
        container_id = "d" * 64
        card = self.navigation.create_card({"title": "Selected", "card_type": "container", "container_id": container_id})
        engine = self.Engine([{"id": container_id, "labels": {"qnap.monitoring.web": "true", "qnap.monitoring.port": "19090"}, "ports": [{"PublicPort": 19090, "Type": "tcp"}, {"PublicPort": 19091, "Type": "tcp"}]}])
        result = self.service.refresh_internal_urls(engine, apply=True)
        self.assertEqual(result["updated"], 1)
        self.assertEqual(self.navigation.get_card(card["card_id"])["internal_url"], "http://nas.local:19090")

    def test_internal_refresh_preserves_manual_lock_and_manual_url(self):
        self.policy_store.update_policy("local", {"internal_host": "nas.local"})
        manual_id = "e" * 64
        locked_id = "f" * 64
        manual = self.navigation.create_card({"title": "Manual", "card_type": "container", "container_id": manual_id, "internal_url": "https://manual.example.com", "url_source": "manual"})
        locked = self.navigation.create_card({"title": "Locked", "card_type": "container", "container_id": locked_id, "manual_lock": True})
        engine = self.Engine([
            {"id": manual_id, "labels": {"qnap.monitoring.web": "true"}, "ports": [{"PublicPort": 18080, "Type": "tcp"}]},
            {"id": locked_id, "labels": {"qnap.monitoring.web": "true"}, "ports": [{"PublicPort": 18081, "Type": "tcp"}]},
        ])
        result = self.service.refresh_internal_urls(engine, apply=True)
        self.assertEqual(result["updated"], 0)
        self.assertEqual(self.navigation.get_card(manual["card_id"])["internal_url"], "https://manual.example.com")
        self.assertIsNone(self.navigation.get_card(locked["card_id"])["internal_url"])

    def test_auto_mode_uses_server_peer_ip_and_ignores_untrusted_forwarded_header(self):
        self.policy_store.update_policy("local", {"mode": "auto", "internal_cidrs": ["192.168.10.0/24"]})
        card = self.navigation.create_card({"title": "Service", "internal_url": "http://nas.local:8080", "external_url": "https://public.example.com"})
        internal = self.service.resolve_url(card["card_id"], peer_ip="192.168.10.20", forwarded_for="8.8.8.8")
        external = self.service.resolve_url(card["card_id"], peer_ip="8.8.8.8", forwarded_for="192.168.10.20")
        self.assertEqual(internal["mode"], "internal")
        self.assertEqual(internal["url"], "http://nas.local:8080")
        self.assertEqual(external["mode"], "external")
        self.assertEqual(external["url"], "https://public.example.com")

    def test_auto_mode_trusts_forwarded_chain_only_from_configured_proxy(self):
        self.policy_store.update_policy("local", {"mode": "auto", "internal_cidrs": ["192.168.10.0/24"], "trusted_proxy_cidrs": ["10.0.0.0/8"]})
        card = self.navigation.create_card({"title": "Service", "internal_url": "http://nas.local", "external_url": "https://public.example.com"})
        result = self.service.resolve_url(card["card_id"], peer_ip="10.0.0.2", forwarded_for="192.168.10.20, 10.0.0.1")
        self.assertEqual(result["mode"], "internal")
        self.assertEqual(result["client_ip_classification_source"], "trusted_proxy_chain")

    def test_auto_mode_defaults_to_external_when_no_internal_cidrs_are_configured(self):
        self.policy_store.update_policy("local", {"mode": "auto"})
        card = self.navigation.create_card({"title": "Service", "internal_url": "http://nas.local", "external_url": "https://public.example.com"})
        result = self.service.resolve_url(card["card_id"], peer_ip="192.168.1.20")
        self.assertEqual(result["mode"], "external")

    def test_external_mode_does_not_fallback_to_internal_url(self):
        self.policy_store.update_policy("local", {"mode": "external"})
        card = self.navigation.create_card({"title": "Private", "internal_url": "http://nas.local:8080"})
        result = self.service.resolve_url(card["card_id"], peer_ip="192.168.1.20")
        self.assertIsNone(result["url"])
        self.assertEqual(result["reason"], "external_url_unavailable")

    def test_external_base_url_is_only_a_custom_card_fallback(self):
        self.policy_store.update_policy("local", {"mode": "external", "external_base_url": "https://portal.example.com:9443"})
        custom = self.navigation.create_card({"title": "Portal"})
        container = self.navigation.create_card({"title": "Container", "card_type": "container", "container_id": "9" * 64})
        self.assertEqual(self.service.resolve_url(custom["card_id"], peer_ip="8.8.8.8")["url"], "https://portal.example.com:9443")
        self.assertIsNone(self.service.resolve_url(container["card_id"], peer_ip="8.8.8.8")["url"])


class AddressingApiContractTests(unittest.TestCase):
    def test_router_imports_and_registers_expected_paths(self):
        from app.api.addressing import router
        paths = {route.path for route in router.routes}
        expected = {
            "/api/navigation/address-policy/{node_id}",
            "/api/navigation/lucky/test",
            "/api/navigation/lucky/sync",
            "/api/navigation/lucky/rules",
            "/api/navigation/lucky/mappings",
            "/api/navigation/lucky/mappings/{card_id}",
            "/api/navigation/addressing/refresh-internal",
            "/api/navigation/cards/{card_id}/resolved-url",
        }
        self.assertTrue(expected.issubset(paths))

    def test_routes_and_server_side_security_dependencies_are_present(self):
        source = (PAYLOAD_ROOT / "app/api/addressing.py").read_text(encoding="utf-8")
        required = (
            'APIRouter(prefix="/api/navigation"',
            '@router.get("/address-policy/{node_id}")',
            '@router.put("/address-policy/{node_id}")',
            '@router.post("/lucky/test")',
            '@router.post("/lucky/sync")',
            '@router.get("/lucky/rules")',
            '@router.put("/lucky/mappings/{card_id}")',
            '@router.delete("/lucky/mappings/{card_id}")',
            '@router.post("/addressing/refresh-internal")',
            '@router.get("/cards/{card_id}/resolved-url")',
            'Depends(require_role("admin"))',
            'Depends(current_user)',
        )
        for value in required:
            with self.subTest(value=value):
                self.assertIn(value, source)


if __name__ == "__main__":
    unittest.main()
