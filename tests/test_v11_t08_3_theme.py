"""Theme settings per scope and wallpaper uploads."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import appearance as appearance_api
from app.api import auth as auth_api
from app.api import display as display_api
from app.auth.login_guard import LoginGuard
from app.services.theme import normalize_theme
from app.storage import wallpaper_store as store_module
from app.storage.app_db import AppDB
from app.storage.wallpaper_store import WallpaperStore, sniff

PASSWORDS = {"admin": "admin-pass-1234", "kid": "kid-pass-12345"}
LAN = ("192.168.1.50", 50000)
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
MP4 = b"\x00\x00\x00\x18ftypisom" + b"\x00" * 64
WEBM = b"\x1a\x45\xdf\xa3" + b"\x00" * 64


class ThemeNormalizeTests(unittest.TestCase):
    def test_defaults_and_clamping(self):
        theme = normalize_theme({"dashboard": {"accent": "#ABCDEF", "blur": 99, "opacity": 5, "wallpaper": {
            "kind": "stars", "asset": "wp_aaaaaaaaaaaaaaaaaaaa", "palette": "nope", "dim": -4, "blur": "12", "mobile": "animate"}},
            "admin": {"accent": "red", "blur": True, "wallpaper": {"kind": "image"}}, "extra": {"x": 1}})
        self.assertEqual(set(theme), {"dashboard", "admin"})
        self.assertEqual(theme["dashboard"]["accent"], "#abcdef")
        self.assertEqual((theme["dashboard"]["blur"], theme["dashboard"]["opacity"]), (40, 30))
        self.assertEqual(theme["dashboard"]["wallpaper"], {"kind": "stars", "scene": "hills", "asset": None, "palette": "aurora", "dim": 0, "blur": 12, "mobile": "animate",
                                                         "url": None, "phone": "same", "phone_asset": None, "phone_url": None})
        self.assertEqual(theme["admin"]["accent"], None)
        self.assertIsNone(theme["admin"]["blur"])
        self.assertEqual(theme["admin"]["wallpaper"]["kind"], "scene", "an image wallpaper without a file gives way to the landscape")

    def test_file_types_come_from_their_bytes(self):
        self.assertEqual(sniff(PNG), "image/png")
        self.assertEqual(sniff(b"\xff\xd8\xff\xe0"), "image/jpeg")
        self.assertEqual(sniff(b"RIFF\x00\x00\x00\x00WEBPVP8 "), "image/webp")
        self.assertEqual(sniff(b"\x00\x00\x00\x1cftypavif"), "image/avif")
        self.assertEqual(sniff(MP4), "video/mp4")
        self.assertEqual(sniff(WEBM), "video/webm")
        for refused in (b"<svg xmlns='http://www.w3.org/2000/svg'>", b"<html><script>", b"\x00\x00\x00\x14ftypqt  ", b"%PDF-1.7"):
            self.assertIsNone(sniff(refused), refused)


class WallpaperApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "app.db"
        self.db = AppDB(self.path, "admin", "initial-pass-123")
        self.db.set_password(1, PASSWORDS["admin"], must_change=False)
        kid = self.db.create_user("kid", PASSWORDS["kid"], "viewer")
        self.db.set_password(kid["id"], PASSWORDS["kid"], must_change=False)
        self.kid_id = kid["id"]
        app = FastAPI()
        app.state.app_db = self.db
        app.state.login_guard = LoginGuard()
        for router in (auth_api.router, appearance_api.router, display_api.router):
            app.include_router(router)
        self.app = app
        self.env = mock.patch.dict(os.environ, {"QNAP_TRUSTED_PROXIES": "none"})
        self.env.start()
        self.admin = self.signed_in("admin")
        self.kid = self.signed_in("kid")
        self.folder = Path(self.tmp.name) / "wallpapers"

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def signed_in(self, name):
        client = TestClient(self.app, client=LAN)
        self.addCleanup(client.close)
        self.assertEqual(client.post("/api/auth/login", json={"username": name, "password": PASSWORDS[name]}).status_code, 200)
        return client

    def upload(self, client, data, name="bg.png"):
        return client.post("/api/appearance/wallpapers", content=data, headers={"Content-Type": "application/octet-stream", "X-File-Name": name})

    def test_upload_list_serve_and_delete_own_wallpapers(self):
        created = self.upload(self.kid, PNG, "%E5%AE%A2%E5%8E%85.png")
        self.assertEqual(created.status_code, 201, created.text)
        item = created.json()
        self.assertEqual((item["kind"], item["mime"], item["name"]), ("image", "image/png", "客厅.png"))
        self.assertRegex(item["wallpaper_id"], r"^wp_")
        self.assertTrue((self.folder / f"{item['wallpaper_id']}.png").is_file())
        listing = self.kid.get("/api/appearance/wallpapers").json()
        self.assertEqual([entry["wallpaper_id"] for entry in listing["items"]], [item["wallpaper_id"]])
        self.assertEqual(listing["usage"], {"count": 1, "bytes": len(PNG)})

        served = self.kid.get(item["url"])
        self.assertEqual(served.status_code, 200)
        self.assertEqual(served.content, PNG)
        self.assertEqual(served.headers["content-type"], "image/png")
        self.assertIn("sandbox", served.headers["content-security-policy"])
        self.assertIn("immutable", served.headers["cache-control"])
        self.assertEqual(self.admin.get(item["url"]).status_code, 404, "other users cannot read someone's wallpaper")
        self.assertEqual(self.admin.delete(item["url"]).status_code, 404)

        self.assertEqual(self.kid.delete(item["url"]).json()["deleted"], True)
        self.assertFalse((self.folder / f"{item['wallpaper_id']}.png").exists())
        self.assertEqual(self.kid.get(item["url"]).status_code, 404)

    def test_videos_support_range_requests(self):
        item = self.upload(self.kid, MP4, "clip.mp4").json()
        self.assertEqual(item["kind"], "video")
        partial = self.kid.get(item["url"], headers={"Range": "bytes=0-7"})
        self.assertEqual(partial.status_code, 206)
        self.assertEqual(partial.content, MP4[:8])

    def test_refuses_unknown_types_oversize_files_and_full_quota(self):
        refused = self.upload(self.kid, b"<svg onload=alert(1)>", "x.png")
        self.assertEqual((refused.status_code, refused.json()["code"]), (415, "unsupported_wallpaper_type"))
        self.assertEqual(self.upload(self.kid, b"").status_code, 415)
        with mock.patch.object(store_module, "IMAGE_MAX_BYTES", 16):
            self.assertEqual(self.upload(self.kid, PNG).json()["code"], "wallpaper_too_large")
        with mock.patch.object(appearance_api, "VIDEO_MAX_BYTES", 16):
            self.assertEqual(self.upload(self.kid, PNG).status_code, 413, "streamed bodies stop at the largest limit")
        with mock.patch.object(store_module, "USER_MAX_COUNT", 2):
            self.assertEqual(self.upload(self.kid, PNG).status_code, 201)
            self.assertEqual(self.upload(self.kid, WEBM).status_code, 201)
            self.assertEqual(self.upload(self.kid, PNG).json()["code"], "wallpaper_quota_exceeded")
        self.assertEqual(sorted(path.suffix for path in self.folder.iterdir()), [".png", ".webm"], "no partial files left behind")

    def test_theme_is_saved_per_scope_and_checks_wallpaper_ownership(self):
        mine = self.upload(self.kid, PNG).json()
        theirs = self.upload(self.admin, PNG).json()
        theme = {"dashboard": {"accent": "#16a34a", "opacity": 70, "wallpaper": {"kind": "image", "asset": mine["wallpaper_id"], "dim": 40}},
                 "admin": {"wallpaper": {"kind": "particles", "palette": "ocean"}}}
        saved = self.kid.put("/api/auth/appearance/theme", json={"theme": theme})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["theme"]["dashboard"]["wallpaper"]["asset"], mine["wallpaper_id"])
        stored = self.kid.get("/api/auth/appearance").json()["preferences"]["theme"]
        self.assertEqual((stored["dashboard"]["accent"], stored["admin"]["wallpaper"]["kind"]), ("#16a34a", "particles"))

        for asset, kind in ((theirs["wallpaper_id"], "image"), (mine["wallpaper_id"], "video")):
            wrong = self.kid.put("/api/auth/appearance/theme", json={"theme": {"dashboard": {"wallpaper": {"kind": kind, "asset": asset}}}})
            self.assertEqual((wrong.status_code, wrong.json()["code"]), (422, "wallpaper_not_found"))

        # Saving the other appearance settings keeps the theme.
        self.assertEqual(self.kid.put("/api/auth/appearance", json={"preferences": {"design": "keys", "theme": {}}}).status_code, 200)
        stored = self.kid.get("/api/auth/appearance").json()["preferences"]
        self.assertEqual((stored["design"], stored["theme"]["dashboard"]["accent"]), ("keys", "#16a34a"))

        # Deleting the wallpaper in use brings the landscape back.
        result = self.kid.delete(mine["url"]).json()
        self.assertEqual(result["theme"]["dashboard"]["wallpaper"]["kind"], "scene")
        stored = self.kid.get("/api/auth/appearance").json()["preferences"]["theme"]
        self.assertEqual((stored["dashboard"]["wallpaper"]["kind"], stored["dashboard"]["accent"]), ("scene", "#16a34a"))

    def test_display_screens_see_the_owner_wallpaper_but_cannot_change_anything(self):
        item = self.upload(self.kid, PNG).json()
        link = self.admin.post("/api/display-links", json={"name": "客厅电视", "user_id": self.kid_id})
        self.assertEqual(link.status_code, 200, link.text)
        screen = TestClient(self.app, client=LAN)
        self.addCleanup(screen.close)
        self.assertEqual(screen.post("/api/display/claim", json={"token": link.json()["token"]}).status_code, 200)
        self.assertEqual(screen.get(item["url"]).status_code, 200)
        self.assertEqual(self.upload(screen, PNG).status_code, 403)
        self.assertEqual(screen.put("/api/auth/appearance/theme", json={"theme": {}}).status_code, 403)
        self.assertEqual(screen.delete(item["url"]).status_code, 403)

    def test_prune_removes_orphans_and_stale_partials(self):
        item = self.upload(self.kid, PNG).json()
        store = WallpaperStore(self.path, self.folder)
        (self.folder / "wp_orphanorphanorphan.png").write_bytes(PNG)
        stale = self.folder / ".upload-old.part"
        stale.write_bytes(b"x")
        os.utime(stale, (1, 1))
        fresh = self.folder / ".upload-new.part"
        fresh.write_bytes(b"x")
        self.assertEqual(store.prune(), 2)
        self.assertEqual(sorted(path.name for path in self.folder.iterdir()), sorted([f"{item['wallpaper_id']}.png", ".upload-new.part"]))
        (self.folder / f"{item['wallpaper_id']}.png").unlink()
        store.prune()
        self.assertEqual(self.kid.get("/api/appearance/wallpapers").json()["items"], [])


if __name__ == "__main__":
    unittest.main()
