#!/usr/bin/env python3
"""Merge translations into frontend/src/i18n/en.json.

Reads lines ``<id>|<English>`` from stdin. Each id must exist in source.json
and keep exactly the placeholders ({0}, {1}, ...) of its Chinese text.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

FOLDER = Path(__file__).resolve().parents[1] / "frontend" / "src" / "i18n"


def main() -> int:
    source = {entry["id"]: entry["zh"] for entry in json.loads((FOLDER / "source.json").read_text(encoding="utf-8"))}
    path = FOLDER / "en.json"
    english = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    errors, added = [], 0
    for number, line in enumerate(sys.stdin, 1):
        line = line.rstrip("\n")
        if not line.strip():
            continue
        key, _, text = line.partition("|")
        key, text = key.strip(), text.strip().replace("\\n", "\n")
        if key not in source:
            errors.append(f"line {number}: unknown id {key}")
            continue
        if sorted(re.findall(r"\{\d+\}", source[key])) != sorted(re.findall(r"\{\d+\}", text)):
            errors.append(f"line {number}: placeholders differ for {key}: {source[key]!r} -> {text!r}")
            continue
        if not text or (re.search(r"[\u3400-\u9fff]", text) and text != source[key]):
            errors.append(f"line {number}: translation for {key} is empty or still Chinese")
            continue
        english[key] = text
        added += 1
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    path.write_text(json.dumps(dict(sorted(english.items())), ensure_ascii=False, indent=0) + "\n", encoding="utf-8")
    print(f"{added} added, {len(english)}/{len(source)} translated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
