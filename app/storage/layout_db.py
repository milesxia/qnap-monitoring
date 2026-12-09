"""Per-user dashboard layouts, keyed by page, device class and layout mode.

The frontend owns the layout schema; the server only bounds its size and
shape. Rows live in app.db and are removed with their user.
"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

PAGES = {"desktop", "dashboard"}
DEVICES = {"desktop", "mobile"}
MODES = {"default", "display"}
MAX_LAYOUT_BYTES = 64 * 1024


class LayoutError(ValueError):
    def __init__(self, code: str, message: str, status_code: int = 422):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class LayoutStore:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        with self._connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS dashboard_layouts (
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    page TEXT NOT NULL,
                    device TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    layout_json TEXT NOT NULL,
                    updated_at INTEGER NOT NULL,
                    PRIMARY KEY (user_id, page, device, mode)
                )""")

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    @staticmethod
    def check_key(page: str, device: str, mode: str) -> None:
        if page not in PAGES:
            raise LayoutError("invalid_layout_page", "Unknown layout page")
        if device not in DEVICES:
            raise LayoutError("invalid_layout_device", "Device must be desktop or mobile")
        if mode not in MODES:
            raise LayoutError("invalid_layout_mode", "Mode must be default or display")

    def get(self, user_id: int, page: str, device: str, mode: str = "default") -> dict[str, Any] | None:
        self.check_key(page, device, mode)
        with self._connect() as conn:
            row = conn.execute("SELECT layout_json, updated_at FROM dashboard_layouts WHERE user_id=? AND page=? AND device=? AND mode=?",
                               (user_id, page, device, mode)).fetchone()
        if not row:
            return None
        return {"layout": json.loads(row["layout_json"]), "updated_at": row["updated_at"]}

    def save(self, user_id: int, page: str, device: str, mode: str, layout: Any,
             expected_updated_at: int | None = None) -> dict[str, Any]:
        self.check_key(page, device, mode)
        if not isinstance(layout, dict) or not isinstance(layout.get("items", []), list):
            raise LayoutError("invalid_layout", "Layout must be an object with an items list")
        raw = json.dumps(layout, ensure_ascii=False, separators=(",", ":"))
        if len(raw.encode("utf-8")) > MAX_LAYOUT_BYTES:
            raise LayoutError("layout_too_large", "Layout exceeds 64 KiB", 413)
        now = int(time.time() * 1000)
        with self._connect() as conn:
            current = conn.execute("SELECT updated_at FROM dashboard_layouts WHERE user_id=? AND page=? AND device=? AND mode=?",
                                   (user_id, page, device, mode)).fetchone()
            if expected_updated_at is not None and current and current["updated_at"] != expected_updated_at:
                raise LayoutError("layout_conflict", "The layout was changed on another device", 409)
            conn.execute("""INSERT INTO dashboard_layouts(user_id,page,device,mode,layout_json,updated_at) VALUES(?,?,?,?,?,?)
                ON CONFLICT(user_id,page,device,mode) DO UPDATE SET layout_json=excluded.layout_json, updated_at=excluded.updated_at""",
                         (user_id, page, device, mode, raw, now))
        return {"layout": layout, "updated_at": now}

    def delete(self, user_id: int, page: str, device: str, mode: str = "default") -> bool:
        self.check_key(page, device, mode)
        with self._connect() as conn:
            return conn.execute("DELETE FROM dashboard_layouts WHERE user_id=? AND page=? AND device=? AND mode=?",
                                (user_id, page, device, mode)).rowcount > 0
