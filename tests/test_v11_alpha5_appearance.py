"""Address and phone wallpapers, card corners, icon shape, open mode and the light/dark switch."""
from __future__ import annotations

import unittest

from app.api.auth import normalize_appearance_preferences
from app.services.theme import clean_url, drop_asset, normalize_theme, referenced_assets
from tests import test_v11_t08_3_theme as base

PNG = base.PNG

ASSET = "wp_" + "c" * 20


class ThemeFieldTests(unittest.TestCase):
    def test_addresses_must_be_plain_http_pictures(self):
        self.assertEqual(clean_url(" https://example.com/a.jpg "), "https://example.com/a.jpg")
        for bad in ("javascript:alert(1)", "https://example.com/a b.jpg", 'https://example.com/a".jpg', "https://example.com/a).jpg",
                    "https://user:pw@example.com/a.jpg", "ftp://example.com/a.jpg", "https://" + "a" * 1000 + ".com", None, 5):
            self.assertIsNone(clean_url(bad), bad)

    def test_new_fields_are_normalised(self):
        theme = normalize_theme({"dashboard": {"card_radius": 99, "icon_shape": "circle", "wallpaper": {
            "kind": "url", "url": "https://example.com/a.jpg", "phone": "image", "phone_asset": ASSET}},
            "admin": {"icon_shape": "star", "wallpaper": {"kind": "url", "url": "nope", "phone": "url", "phone_url": "bad"}}})
        dashboard, admin = theme["dashboard"], theme["admin"]
        self.assertEqual((dashboard["card_radius"], dashboard["icon_shape"]), (28, "circle"))
        self.assertEqual(dashboard["wallpaper"]["kind"], "url")
        self.assertEqual((dashboard["wallpaper"]["phone"], dashboard["wallpaper"]["phone_asset"]), ("image", ASSET))
        self.assertEqual((admin["card_radius"], admin["icon_shape"]), (None, "rounded"))
        self.assertEqual(admin["wallpaper"]["kind"], "none", "an address wallpaper without a usable address is off")
        self.assertEqual(admin["wallpaper"]["phone"], "same")
        self.assertIn(("dashboard", "image", ASSET), referenced_assets(theme))
        self.assertTrue(drop_asset(theme, ASSET))
        self.assertEqual((theme["dashboard"]["wallpaper"]["phone"], theme["dashboard"]["wallpaper"]["phone_asset"]), ("same", None))

    def test_open_mode_and_dark_skin_preferences(self):
        prefs = normalize_appearance_preferences({"openMode": "viewer", "darkSkin": "glass"})
        self.assertEqual((prefs["openMode"], prefs["darkSkin"]), ("viewer", "glass"))
        prefs = normalize_appearance_preferences({"openMode": "popup", "darkSkin": "light"})
        self.assertEqual((prefs["openMode"], prefs["darkSkin"]), ("tab", "classic"))


class PhoneWallpaperApiTests(unittest.TestCase):
    # The same app and signed-in users as the wallpaper tests, without running those again.
    setUp = base.WallpaperApiTests.setUp
    tearDown = base.WallpaperApiTests.tearDown
    signed_in = base.WallpaperApiTests.signed_in
    upload = base.WallpaperApiTests.upload

    def test_phone_wallpaper_must_exist_and_follows_deletion(self):
        missing = self.kid.put("/api/auth/appearance/theme", json={"theme": {"dashboard": {"wallpaper": {"phone": "image", "phone_asset": ASSET}}}})
        self.assertEqual(missing.status_code, 422)
        self.assertEqual(missing.json()["code"], "wallpaper_not_found")
        item = self.upload(self.kid, PNG, "phone.png").json()
        saved = self.kid.put("/api/auth/appearance/theme", json={"theme": {"dashboard": {
            "wallpaper": {"kind": "url", "url": "https://example.com/desk.jpg", "phone": "image", "phone_asset": item["wallpaper_id"]}}}})
        self.assertEqual(saved.status_code, 200, saved.text)
        result = self.kid.delete(item["url"]).json()
        self.assertEqual(result["theme"]["dashboard"]["wallpaper"]["phone"], "same")
        self.assertEqual(result["theme"]["dashboard"]["wallpaper"]["kind"], "url", "the address wallpaper stays")


if __name__ == "__main__":
    unittest.main()
