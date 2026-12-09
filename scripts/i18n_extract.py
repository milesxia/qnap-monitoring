#!/usr/bin/env python3
"""Collect every Chinese UI string into frontend/src/i18n/source.json.

The English interface translates what is on screen with this catalogue (see
frontend/src/i18n/index.js), so the components keep their Chinese text and
need no per-string keys. Strings that mix text and values become patterns:
template text ``已用 {{ n }} 个`` and template literals ``已用 ${n} 个`` are
both recorded as ``已用 {0} 个``.

    python3 scripts/i18n_extract.py          # rewrite source.json
    python3 scripts/i18n_extract.py --check  # fail if source.json is stale

    python3 scripts/i18n_extract.py --list [--missing]  # authoring list

Translations live in frontend/src/i18n/en.json, keyed by the ids here;
tests/test_v11_i18n.py fails when one is missing.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend" / "src"
BACKEND = ROOT / "app"
OUTPUT = FRONTEND / "i18n" / "source.json"
CJK = re.compile(r"[㐀-鿿]")
ATTRS = {"placeholder", "title", "aria-label", "alt", "label"}
PLACEHOLDER = ""


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def unescape_js(raw: str) -> str:
    def repl(match: re.Match) -> str:
        code = match.group(1)
        if code.startswith("u"):
            return chr(int(code[1:], 16))
        return {"n": "\n", "t": "\t", "r": "", "\\": "\\", "'": "'", '"': '"', "`": "`", "$": "$"}.get(code, code)
    return re.sub(r"\\(u[0-9a-fA-F]{4}|.)", repl, raw)


class Collector:
    def __init__(self):
        self.found: dict[str, set[str]] = {}

    def add(self, text: str, where: str) -> None:
        text = norm(text)
        static = text.replace(PLACEHOLDER, "")
        if not CJK.search(static) or len(text) > 600:
            return
        index = 0

        def number(_: re.Match) -> str:
            nonlocal index
            index += 1
            return "{%d}" % (index - 1)
        key = re.sub(PLACEHOLDER, number, text)
        self.found.setdefault(key, set()).add(where)


def lex_js(code: str, collector: Collector, where: str) -> None:
    """Walks JavaScript source, recording string and template literals."""
    i, n = 0, len(code)
    while i < n:
        ch = code[i]
        if code.startswith("//", i):
            end = code.find("\n", i)
            i = n if end < 0 else end
        elif code.startswith("/*", i):
            end = code.find("*/", i + 2)
            i = n if end < 0 else end + 2
        elif ch in "'\"":
            j = i + 1
            while j < n and code[j] != ch and code[j] != "\n":
                j += 2 if code[j] == "\\" else 1
            collector.add(unescape_js(code[i + 1:j]), where)
            i = j + 1
        elif ch == "`":
            i = lex_template(code, i + 1, collector, where)
        else:
            i += 1


def lex_template(code: str, i: int, collector: Collector, where: str) -> int:
    parts: list[str] = []
    static = ""
    n = len(code)
    while i < n:
        if code[i] == "\\":
            static += code[i:i + 2]
            i += 2
        elif code[i] == "`":
            parts.append(unescape_js(static))
            collector.add(PLACEHOLDER.join(parts), where)
            return i + 1
        elif code.startswith("${", i):
            parts.append(unescape_js(static))
            static = ""
            depth, j = 1, i + 2
            while j < n and depth:
                if code[j] in "'\"`":
                    quote = code[j]
                    j += 1
                    while j < n and code[j] != quote:
                        j += 2 if code[j] == "\\" else 1
                elif code[j] == "{":
                    depth += 1
                elif code[j] == "}":
                    depth -= 1
                j += 1
            lex_js(code[i + 2:j - 1], collector, where)
            i = j
        else:
            static += code[i]
            i += 1
    return n


def lex_vue_template(html: str, collector: Collector, where: str) -> None:
    html = re.sub(r"<!--.*?-->", "", html, flags=re.S)
    i, n = 0, len(html)
    while i < n:
        if html[i] == "<":
            j = i + 1
            quote = None
            while j < n and (quote or html[j] != ">"):
                if quote and html[j] == quote:
                    quote = None
                elif not quote and html[j] in "'\"":
                    quote = html[j]
                j += 1
            tag = html[i + 1:j]
            for name, value in re.findall(r'([:@#\w.-]+)\s*=\s*"([^"]*)"', tag):
                if name.startswith((":", "@", "#", "v-")):
                    lex_js(value, collector, where)
                elif name in ATTRS:
                    collector.add(value, where)
            i = j + 1
        else:
            j = html.find("<", i)
            j = n if j < 0 else j
            text = html[i:j]
            pieces = re.split(r"\{\{(.*?)\}\}", text, flags=re.S)
            for expression in pieces[1::2]:
                lex_js(expression, collector, where)
            collector.add(PLACEHOLDER.join(pieces[0::2]), where)
            i = j


def lex_python(code: str, collector: Collector, where: str) -> None:
    pattern = re.compile(r'(?P<prefix>[rRbBfF]{0,2})(?P<quote>"""|\'\'\'|"|\')')
    i = 0
    while True:
        match = pattern.search(code, i)
        if not match:
            return
        start = match.start()
        line_start = code.rfind("\n", 0, start) + 1
        if "#" in code[line_start:start]:
            i = code.find("\n", start)
            if i < 0:
                return
            continue
        quote, prefix = match.group("quote"), match.group("prefix").lower()
        j = match.end()
        body_start = j
        while j < len(code) and not code.startswith(quote, j):
            j += 2 if code[j] == "\\" else 1
        body = code[body_start:j]
        i = j + len(quote)
        if len(quote) == 3 or "b" in prefix:
            continue
        if "f" in prefix:
            body = re.sub(r"\{[^{}]*\}", PLACEHOLDER, body.replace("{{", "").replace("}}", "")).replace("", "{").replace("", "}")
        collector.add(body.replace("\\n", "\n"), where)


def collect() -> dict[str, set[str]]:
    collector = Collector()
    for path in sorted(FRONTEND.rglob("*")):
        if path.suffix not in (".vue", ".js") or "i18n" in path.parts:
            continue
        rel = str(path.relative_to(ROOT))
        text = path.read_text(encoding="utf-8")
        if path.suffix == ".js":
            lex_js(text, collector, rel)
            continue
        template = re.search(r"^<template>\n(.*)^</template>", text, flags=re.S | re.M)
        if template:
            lex_vue_template(template.group(1), collector, rel)
        for script in re.findall(r"<script[^>]*>(.*?)</script>", text, flags=re.S):
            lex_js(script, collector, rel)
    for path in sorted(BACKEND.rglob("*.py")):
        lex_python(path.read_text(encoding="utf-8"), collector, str(path.relative_to(ROOT)))
    # Built-in icon titles are shown in the icon picker (aliases are search keys only).
    catalog = BACKEND / "assets" / "navigation-icons" / "catalog.json"
    for icon in json.loads(catalog.read_text(encoding="utf-8")).get("icons", []):
        if isinstance(icon.get("title"), str):
            collector.add(icon["title"], str(catalog.relative_to(ROOT)))
    return collector.found


def string_id(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]


def build() -> list[dict]:
    entries = []
    for text, places in sorted(collect().items()):
        entries.append({"id": string_id(text), "zh": text, "where": sorted(places)[0]})
    ids = [entry["id"] for entry in entries]
    assert len(ids) == len(set(ids)), "id collision; lengthen string_id"
    return entries


def main() -> int:
    entries = build()
    if "--list" in sys.argv:
        # Authoring aid: id, first file and text, grouped by file.
        translated = json.loads((OUTPUT.parent / "en.json").read_text(encoding="utf-8")) if (OUTPUT.parent / "en.json").exists() else {}
        for entry in sorted(entries, key=lambda item: (item["where"], item["zh"])):
            if "--missing" not in sys.argv or entry["id"] not in translated:
                print(f"{entry['id']}|{entry['where'].split('/')[-1]}|{entry['zh']}".replace("\n", "\\n"))
        return 0
    shipped = [{"id": entry["id"], "zh": entry["zh"]} for entry in entries]
    rendered = json.dumps(shipped, ensure_ascii=False, separators=(",", ":")) + "\n"
    if "--check" in sys.argv:
        if not OUTPUT.exists() or OUTPUT.read_text(encoding="utf-8") != rendered:
            print("frontend/src/i18n/source.json is out of date; run scripts/i18n_extract.py", file=sys.stderr)
            return 1
        return 0
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(rendered, encoding="utf-8")
    print(f"{len(entries)} strings")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
