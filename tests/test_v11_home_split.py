"""Home page: live monitoring on the left, service cards on the right, on one screen."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

from app.api.auth import normalize_appearance_preferences

SRC = Path(__file__).resolve().parents[1] / "frontend" / "src"


class HomeSplitTests(unittest.TestCase):
    def setUp(self):
        self.app = (SRC / "App.vue").read_text(encoding="utf-8")
        self.css = (SRC / "home.css").read_text(encoding="utf-8")
        self.layouts = (SRC / "dashboardLayouts.css").read_text(encoding="utf-8")

    def test_ratio_presets_are_saved_with_the_account(self):
        self.assertEqual(normalize_appearance_preferences({"homeSplit": "60"})["homeSplit"], "60")
        for bad in ("70", 50, None, "<script>"):
            self.assertEqual(normalize_appearance_preferences({"homeSplit": bad})["homeSplit"], "50")
        for ratio in ("40", "50", "60"):
            self.assertIn(f"id: '{ratio}'", self.app)
        self.assertIn("homeSplit: homeSplit.value,", self.app)
        self.assertIn('@click="setHomeSplit(item.id)"', self.app)

    def test_landscape_screens_split_and_each_side_scrolls(self):
        block = self.css.split("@media (min-width: 900px) and (orientation: landscape) {", 1)[1].split("\n}\n", 1)[0]
        self.assertIn('[data-direction="row"][data-split="40"] { grid-template-columns: minmax(0, 4fr) minmax(0, 6fr); }', block)
        self.assertIn('[data-direction="row"][data-split="60"] { grid-template-columns: minmax(0, 6fr) minmax(0, 4fr); }', block)
        # Swapped, the cards come first, so the tracks trade places too.
        self.assertIn('[data-direction="row"][data-swap="true"][data-split="40"] { grid-template-columns: minmax(0, 6fr) minmax(0, 4fr); }', block)
        # Top / bottom uses the same shares as heights.
        self.assertIn('[data-direction="column"][data-split="40"] { grid-template-rows: minmax(0, 4fr) minmax(0, 6fr); }', block)
        self.assertIn("overflow-y: auto", block)
        # Outside that query (phones, portrait tablets) the panes stack.
        self.assertIn(".home-split { display: grid; grid-template-columns: minmax(0, 1fr);", self.css)

    def test_direction_and_swap_are_saved_with_the_account(self):
        prefs = normalize_appearance_preferences({"homeDirection": "column", "homeSwap": True})
        self.assertEqual((prefs["homeDirection"], prefs["homeSwap"]), ("column", True))
        prefs = normalize_appearance_preferences({"homeDirection": "diagonal", "homeSwap": "yes"})
        self.assertEqual((prefs["homeDirection"], prefs["homeSwap"]), ("row", False))
        self.assertIn(':data-direction="homeDirection"', self.app)
        self.assertIn('.home-split[data-swap="true"] .home-pane--monitor { order: 2; }', self.css)

    def test_settings_open_as_a_drawer_over_the_home_page(self):
        self.assertIn('<aside v-if="settingsOpen" class="content settings-page home-settings-drawer"', self.app)
        self.assertIn("get('embed') === 'home-settings'", self.app)
        self.assertNotIn("page.value = 'settings'", self.app)

    def test_dashboard_templates_follow_their_pane_not_the_window(self):
        self.assertIn("container-name: qm-monitor", self.css)
        self.assertIn("@container qm-monitor (min-width: 1000px) {", self.layouts)
        self.assertNotRegex(self.layouts, re.compile(r"@media \(min-width: 1100px\)"))
        self.assertIn("import './home.css'", self.app)
