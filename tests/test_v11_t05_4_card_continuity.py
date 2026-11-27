from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.storage.navigation_db import NavigationStore


class CardIconContinuityTests(unittest.TestCase):
    def test_icon_change_preserves_card_urls_and_layout(self):
        with tempfile.TemporaryDirectory() as temp:
            store = NavigationStore(Path(temp) / "app.db")
            card = store.create_card({
                "card_type": "custom", "title": "Media", "icon_ref": "builtin:emby",
                "internal_url": "http://192.168.1.10:8096", "external_url": "https://media.example.com",
                "url_source": "manual", "manual_lock": True, "desktop_layout": {"x": 1, "w": 4},
                "mobile_layout": {"y": 2, "h": 2}, "settings": {"theme": "dark"},
            })
            updated = store.update_card(card["card_id"], {"icon_ref": "cache:00000000-0000-0000-0000-000000000001"})
            self.assertEqual(updated["icon_ref"], "cache:00000000-0000-0000-0000-000000000001")
            self.assertEqual(updated["internal_url"], "http://192.168.1.10:8096")
            self.assertEqual(updated["external_url"], "https://media.example.com")
            self.assertTrue(updated["manual_lock"])
            self.assertEqual(updated["desktop_layout"], {"x": 1, "w": 4})
            self.assertEqual(updated["mobile_layout"], {"y": 2, "h": 2})
            self.assertEqual(updated["settings"], {"theme": "dark"})


if __name__ == "__main__":
    unittest.main()
