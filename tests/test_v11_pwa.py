"""The panel installs as an app: manifest, icons, service worker, registration."""
from __future__ import annotations

import json
import struct
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "frontend" / "public"


def png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()[:24]
    assert data[:8] == b"\x89PNG\r\n\x1a\n", path
    return struct.unpack(">II", data[16:24])


class PwaTests(unittest.TestCase):
    def test_manifest_describes_an_installable_app(self):
        manifest = json.loads((PUBLIC / "manifest.webmanifest").read_text(encoding="utf-8"))
        self.assertEqual((manifest["display"], manifest["start_url"], manifest["scope"]), ("standalone", "/", "/"))
        sizes = {(icon["sizes"], icon.get("purpose", "any")) for icon in manifest["icons"]}
        self.assertTrue({("192x192", "any"), ("512x512", "any"), ("512x512", "maskable")} <= sizes)
        for icon in manifest["icons"]:
            self.assertTrue((PUBLIC / icon["src"].lstrip("/")).is_file(), icon["src"])
        self.assertEqual({item["url"] for item in manifest["shortcuts"]}, {"/monitor?range=24h", "/containers"})

    def test_icons_have_the_declared_sizes(self):
        for name, size in (("icon-192.png", 192), ("icon-512.png", 512), ("icon-maskable-512.png", 512), ("apple-touch-icon.png", 180), ("favicon-32.png", 32)):
            self.assertEqual(png_size(PUBLIC / name), (size, size), name)

    def test_service_worker_never_caches_data(self):
        worker = (PUBLIC / "sw.js").read_text(encoding="utf-8")
        self.assertIn("url.pathname.startsWith('/api/')) return", worker)
        self.assertIn("if (request.method !== 'GET') return", worker)
        self.assertIn("pageFromNetworkFirst", worker)

    def test_page_head_registration_and_serving(self):
        head = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
        for tag in ('rel="manifest" href="/manifest.webmanifest"', 'rel="apple-touch-icon"', 'name="apple-mobile-web-app-capable"'):
            self.assertIn(tag, head)
        main = (ROOT / "frontend" / "src" / "main.js").read_text(encoding="utf-8")
        self.assertIn("'serviceWorker' in navigator && window.isSecureContext", main)
        self.assertIn('mimetypes.add_type("application/manifest+json", ".webmanifest")', (ROOT / "app" / "main.py").read_text(encoding="utf-8"))
        # Shortcuts of an app installed from an earlier version still work.
        self.assertIn("to.query.page === 'history'", (ROOT / "frontend" / "src" / "router.js").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()


class PwaImageTests(unittest.TestCase):
    def test_image_build_copies_every_frontend_input(self):
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        stage = dockerfile.split("AS frontend-build", 1)[1].split("\nFROM ", 1)[0]
        for item in ("frontend/index.html", "frontend/vite.config.js", "frontend/src", "frontend/public"):
            self.assertIn(f"COPY {item} ", stage, item)
