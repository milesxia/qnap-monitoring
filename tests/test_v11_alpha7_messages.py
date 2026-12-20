"""alpha.7 (EVALUATION.md U1): messages the panel shows are written in Chinese.

The interface is Chinese first; the English interface translates through
frontend/src/i18n/en.json (tests/test_v11_i18n.py makes sure every Chinese
string has its English). Error codes stay English: only the sentence changes.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CJK = re.compile(r"[\u4e00-\u9fff]")
# XxxError("code", "message"), {"message": "..."} and HTTPException(detail="...").
PATTERNS = (
    re.compile(r'\w*Error\(\s*"[a-z0-9_.]+"\s*,\s*f?"((?:[^"\\]|\\.)*)"'),
    re.compile(r'\w*Error\(\s*[\w.()]+\s*,\s*f?"((?:[^"\\]|\\.)*)"'),
    re.compile(r'"message":\s*f?"((?:[^"\\]|\\.)*)"'),
    re.compile(r'detail=f?"((?:[^"\\]|\\.)*)"'),
)


def english_messages() -> list[str]:
    found = []
    for path in sorted((ROOT / "app").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        for pattern in PATTERNS:
            for match in pattern.finditer(text):
                message = match.group(1)
                if CJK.search(message) or not re.search(r"[A-Za-z]{2,} [A-Za-z]{2,}", message):
                    continue  # Chinese already, or a bare code such as "not_found"
                line = text[:match.start()].count("\n") + 1
                found.append(f"{path.relative_to(ROOT)}:{line}: {message[:80]}")
    return found


class BackendMessageTests(unittest.TestCase):
    def test_user_facing_messages_are_chinese(self):
        self.assertEqual(english_messages(), [])

    def test_the_scan_sees_each_form(self):
        samples = ('raise DockerEngineError("docker_engine_disabled", "Docker Engine integration is disabled")',
                   'raise AddressPolicyError(exc.code, "Lucky request failed; check it")',
                   'return {"message": "Preview only. Nothing was saved"}',
                   'raise HTTPException(status_code=404, detail="Integration instance was not found")')
        for sample in samples:
            self.assertTrue(any(pattern.search(sample) for pattern in PATTERNS), sample)

    def test_codes_stay_english(self):
        source = (ROOT / "app/services/docker_engine.py").read_text(encoding="utf-8")
        self.assertIn('DockerEngineError("docker_engine_disabled", "Docker 集成未启用。")', source)


if __name__ == "__main__":
    unittest.main()
