"""Same-origin protection behind the QNAP reverse proxy (HTTPS domain -> http://container:3000)."""
from __future__ import annotations

import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.services.security_center.middleware import (
    SecurityAuditMiddleware, allowed_origins_from_env, origin_check, own_origins,
)

TRUSTED = ("127.0.0.1", 40000)        # loopback is always a trusted proxy (as is the bridge gateway)
LAN_CLIENT = ("192.168.2.50", 40000)  # a browser on the LAN talking to the container directly


def scope(headers, client=TRUSTED, scheme="http"):
    return {
        "type": "http", "scheme": scheme, "client": client,
        "headers": [(name.lower().encode("latin-1"), value.encode("latin-1")) for name, value in headers.items()],
    }


@patch.dict(os.environ, {"QNAP_TRUSTED_PROXIES": ""})
class OriginCheckTests(unittest.TestCase):
    def test_browser_same_origin_label_is_trusted_even_when_the_proxy_rewrites_host(self):
        request = scope({"host": "192.168.2.210:3300", "origin": "https://nas.example.com", "sec-fetch-site": "same-origin"})
        self.assertEqual(origin_check(request), (None, ""))

    def test_cross_site_and_sibling_requests_are_refused(self):
        for site in ("cross-site", "same-site"):
            request = scope({"host": "nas.example.com", "origin": "https://evil.example.com", "sec-fetch-site": site})
            self.assertEqual(origin_check(request), ("origin_rejected", "https://evil.example.com"), site)

    def test_configured_origins_are_allowed(self):
        request = scope({"host": "192.168.2.210:3300", "origin": "https://nas.example.com", "sec-fetch-site": "cross-site"})
        self.assertEqual(origin_check(request, frozenset({"https://nas.example.com"})), (None, ""))

    def test_direct_lan_access_without_fetch_metadata(self):
        request = scope({"host": "192.168.2.210:3300", "origin": "http://192.168.2.210:3300"}, client=LAN_CLIENT)
        self.assertEqual(origin_check(request), (None, ""))

    def test_old_browser_behind_proxy_uses_forwarded_proto_and_host(self):
        preserved = scope({"host": "nas.example.com", "origin": "https://nas.example.com", "x-forwarded-proto": "https"})
        self.assertEqual(origin_check(preserved), (None, ""))
        rewritten = scope({"host": "192.168.2.210:3300", "origin": "https://nas.example.com",
                           "x-forwarded-host": "nas.example.com"})
        self.assertEqual(origin_check(rewritten), (None, ""))
        with_port = scope({"host": "192.168.2.210:3300", "origin": "https://nas.example.com:8443",
                           "x-forwarded-host": "nas.example.com", "x-forwarded-port": "8443", "x-forwarded-proto": "https"})
        self.assertIn("https://nas.example.com:8443", own_origins(with_port))
        self.assertEqual(origin_check(with_port), (None, ""))

    def test_forwarded_headers_from_an_untrusted_client_are_ignored(self):
        spoofed = scope({"host": "192.168.2.210:3300", "origin": "https://evil.example.com",
                         "x-forwarded-host": "evil.example.com", "x-forwarded-proto": "https"}, client=LAN_CLIENT)
        self.assertEqual(origin_check(spoofed)[0], "origin_rejected")

    def test_malformed_or_duplicate_headers_are_refused(self):
        self.assertEqual(origin_check(scope({"host": "a", "origin": "null"}))[0], "origin_rejected")
        duplicate = {"type": "http", "scheme": "http", "client": TRUSTED,
                     "headers": [(b"host", b"a"), (b"origin", b"http://a"), (b"origin", b"http://b")]}
        self.assertEqual(origin_check(duplicate)[0], "origin_rejected")

    def test_requests_without_origin_from_non_browsers_pass(self):
        self.assertEqual(origin_check(scope({"host": "192.168.2.210:3300"}, client=LAN_CLIENT)), (None, ""))

    def test_both_setting_names_are_read(self):
        origins, malformed = allowed_origins_from_env({
            "QNAP_ALLOWED_ORIGINS": "https://nas.example.com/", "QNAP_SECURITY_ALLOWED_ORIGINS": "https://other.example.com:8443",
        })
        self.assertFalse(malformed)
        self.assertEqual(origins, {"https://nas.example.com", "https://other.example.com:8443"})
        self.assertTrue(allowed_origins_from_env({"QNAP_ALLOWED_ORIGINS": "nas.example.com"})[1])


class _Store:
    def __init__(self):
        self.events = []

    def audit(self, **event):
        self.events.append(event)


class MiddlewareTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.state.security_center = SimpleNamespace(store=_Store())

        @app.post("/api/navigation/discovery/scan")
        def scan():
            return {"ok": True}

        app.add_middleware(SecurityAuditMiddleware, owner=app)
        self.client = TestClient(app, base_url="http://192.168.2.210:3300")

    def test_post_through_the_https_proxy_is_accepted(self):
        response = self.client.post("/api/navigation/discovery/scan",
                                    headers={"origin": "https://nas.example.com", "sec-fetch-site": "same-origin"})
        self.assertEqual(response.status_code, 200)

    def test_cross_site_post_is_refused_with_an_actionable_message(self):
        response = self.client.post("/api/navigation/discovery/scan",
                                    headers={"origin": "https://evil.example.com", "sec-fetch-site": "cross-site"})
        self.assertEqual(response.status_code, 403)
        detail = response.json()["detail"]
        self.assertEqual(detail["code"], "origin_rejected")
        self.assertIn("https://evil.example.com", detail["message"])
        self.assertIn("QNAP_ALLOWED_ORIGINS", detail["message"])


if __name__ == "__main__":
    unittest.main()


class WebSocketSchemeTests(unittest.TestCase):
    def test_websocket_scheme_maps_to_the_page_origin(self):
        request = scope({"host": "nas.example.com", "origin": "https://nas.example.com"}, client=LAN_CLIENT, scheme="wss")
        self.assertEqual(origin_check(request), (None, ""))
