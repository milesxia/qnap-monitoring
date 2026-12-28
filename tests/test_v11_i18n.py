"""The English interface catalogue covers every Chinese string in the code."""
from __future__ import annotations

import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
I18N = ROOT / "frontend" / "src" / "i18n"


class CatalogueTests(unittest.TestCase):
    def test_catalogue_matches_the_code(self):
        result = subprocess.run([sys.executable, str(ROOT / "scripts" / "i18n_extract.py"), "--check"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, "Chinese text changed: run scripts/i18n_extract.py and translate the new strings. " + result.stderr)

    def test_every_string_has_an_english_translation_with_the_same_placeholders(self):
        source = json.loads((I18N / "source.json").read_text(encoding="utf-8"))
        english = json.loads((I18N / "en.json").read_text(encoding="utf-8"))
        missing = [entry["zh"] for entry in source if entry["id"] not in english]
        self.assertEqual(missing, [], "untranslated: run scripts/i18n_extract.py --list --missing")
        for entry in source:
            text = english[entry["id"]]
            self.assertEqual(sorted(re.findall(r"\{\d+\}", entry["zh"])), sorted(re.findall(r"\{\d+\}", text)), entry["zh"])
            if re.search(r"[㐀-鿿]", text):
                self.assertEqual(text, entry["zh"], f"translation still Chinese: {text}")
        self.assertEqual(set(english) - {entry["id"] for entry in source}, set(), "translations for strings no longer in the code")

    def test_the_layer_is_wired_in(self):
        main = (ROOT / "frontend" / "src" / "main.js").read_text(encoding="utf-8")
        self.assertIn("prepareI18n().finally(", main)
        self.assertIn("startTranslating()", main)
        src = ROOT / "frontend" / "src"
        self.assertIn("localizeChart(echarts.init(el.value))", (src / "components" / "LineChart.vue").read_text(encoding="utf-8"))
        for rel in ("shell/LoginView.vue", "shell/AccountMenu.vue", "settings/AppearancePage.vue"):
            self.assertIn("<LanguageSwitch />", (src / rel).read_text(encoding="utf-8"), rel)
        runtime = (ROOT / "frontend" / "src" / "i18n" / "index.js").read_text(encoding="utf-8")
        self.assertNotRegex(runtime, r"\(\?<[=!]", "no regex lookbehind: older Safari cannot parse it")
        for path in (ROOT / "frontend" / "src").rglob("*"):
            if path.suffix in (".vue", ".js") and "i18n" not in path.parts:
                self.assertNotIn("'zh-CN'", path.read_text(encoding="utf-8"), f"{path.name}: use uiLocale()")


if __name__ == "__main__":
    unittest.main()
