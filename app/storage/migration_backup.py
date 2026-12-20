"""Shared rules for the database copies made before a schema migration.

A database this process has just created holds nothing to protect, so a
migration on it makes no copy (a fresh install used to start with four).
Old copies are pruned by the hourly housekeeping: each migration keeps its
newest two.
"""
from __future__ import annotations

import re
from pathlib import Path

_created: set[str] = set()
BACKUP = re.compile(r"^(?P<db>.+?)\.pre-(?P<tag>.+?)-(?P<stamp>\d{9,})(?:-\d+)?\.bak$")
KEEP_PER_MIGRATION = 2


def mark_created(path: Path) -> None:
    _created.add(str(Path(path).resolve()))


def created_this_run(path: Path) -> bool:
    return str(Path(path).resolve()) in _created


def prune_backups(directory: Path, keep: int = KEEP_PER_MIGRATION) -> list[str]:
    groups: dict[tuple[str, str], list[Path]] = {}
    for path in Path(directory).glob("*.pre-*.bak"):
        match = BACKUP.match(path.name)
        if match and path.is_file() and not path.is_symlink():
            groups.setdefault((match["db"], match["tag"]), []).append(path)
    removed = []
    for paths in groups.values():
        paths.sort(key=lambda item: (item.stat().st_mtime, item.name), reverse=True)
        for old in paths[keep:]:
            try:
                old.unlink()
                removed.append(old.name)
            except OSError:
                pass
    return sorted(removed)
