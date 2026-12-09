"""Wallpaper images and videos uploaded by users for their own theme.

Files live next to app.db in a `wallpapers` folder under server-chosen names;
the type is decided from the file's own bytes, never from the upload's name or
headers, and SVG or HTML is never accepted.
"""
from __future__ import annotations

import os
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

MIB = 1024 * 1024
IMAGE_MAX_BYTES = 15 * MIB
VIDEO_MAX_BYTES = 80 * MIB
USER_MAX_COUNT = 12
USER_MAX_BYTES = 200 * MIB
EXTENSIONS = {
    "image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif", "image/avif": "avif",
    "video/mp4": "mp4", "video/webm": "webm",
}
_MP4_BRANDS = {b"isom", b"iso2", b"iso4", b"iso5", b"iso6", b"mp41", b"mp42", b"avc1", b"M4V ", b"dash", b"MSNV", b"mmp4"}
_AVIF_BRANDS = {b"avif", b"avis"}


def sniff(head: bytes) -> str | None:
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return "video/webm"
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in _AVIF_BRANDS:
            return "image/avif"
        if brand in _MP4_BRANDS:
            return "video/mp4"
    return None


def kind_of(mime: str) -> str:
    return "video" if mime.startswith("video/") else "image"


class WallpaperError(ValueError):
    def __init__(self, code: str, message: str, status_code: int):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class WallpaperStore:
    def __init__(self, db_path: Path | str, directory: Path | str):
        self.db_path = Path(db_path)
        self.directory = Path(directory)
        self._lock = threading.Lock()
        with self._connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS wallpapers (
                    wallpaper_id TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    kind TEXT NOT NULL CHECK (kind IN ('image', 'video')),
                    mime TEXT NOT NULL,
                    size INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                )""")
            conn.execute("CREATE INDEX IF NOT EXISTS wallpapers_user ON wallpapers(user_id)")

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    @staticmethod
    def _public(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item.pop("user_id", None)
        item["url"] = f"/api/appearance/wallpapers/{item['wallpaper_id']}"
        return item

    def path_for(self, row: dict[str, Any]) -> Path:
        return self.directory / f"{row['wallpaper_id']}.{EXTENSIONS[row['mime']]}"

    def list(self, user_id: int) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM wallpapers WHERE user_id=? ORDER BY created_at DESC, wallpaper_id", (user_id,)).fetchall()
        return [self._public(row) for row in rows]

    def get(self, user_id: int, wallpaper_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM wallpapers WHERE wallpaper_id=? AND user_id=?", (wallpaper_id, user_id)).fetchone()
        return dict(row) if row else None

    def usage(self, user_id: int) -> dict[str, int]:
        with self._connect() as conn:
            count, total = conn.execute("SELECT COUNT(*), COALESCE(SUM(size), 0) FROM wallpapers WHERE user_id=?", (user_id,)).fetchone()
        return {"count": int(count), "bytes": int(total)}

    @staticmethod
    def limits() -> dict[str, int]:
        return {"image_bytes": IMAGE_MAX_BYTES, "video_bytes": VIDEO_MAX_BYTES, "count": USER_MAX_COUNT, "bytes": USER_MAX_BYTES}

    def check_room(self, user_id: int, incoming: int = 0) -> None:
        used = self.usage(user_id)
        if used["count"] >= USER_MAX_COUNT:
            raise WallpaperError("wallpaper_quota_exceeded", f"每个账号最多保存 {USER_MAX_COUNT} 张壁纸，请先删除不用的。", 409)
        if used["bytes"] + incoming > USER_MAX_BYTES:
            raise WallpaperError("wallpaper_quota_exceeded", f"每个账号的壁纸总大小不能超过 {USER_MAX_BYTES // MIB} MB，请先删除不用的。", 409)

    def temp_path(self) -> Path:
        self.directory.mkdir(parents=True, exist_ok=True)
        return self.directory / f".upload-{secrets.token_hex(8)}.part"

    def adopt(self, user_id: int, temp: Path, name: str) -> dict[str, Any]:
        """Validates a fully received upload and stores it for `user_id`."""
        try:
            size = temp.stat().st_size
            with temp.open("rb") as handle:
                mime = sniff(handle.read(32))
            if mime is None:
                raise WallpaperError("unsupported_wallpaper_type", "只支持 JPG、PNG、WebP、GIF、AVIF 图片和 MP4、WebM 视频。", 415)
            kind = kind_of(mime)
            limit = VIDEO_MAX_BYTES if kind == "video" else IMAGE_MAX_BYTES
            if size > limit:
                raise WallpaperError("wallpaper_too_large", f"{'视频' if kind == 'video' else '图片'}不能超过 {limit // MIB} MB。", 413)
            if size == 0:
                raise WallpaperError("unsupported_wallpaper_type", "文件是空的。", 415)
            clean_name = "".join(ch for ch in (name or "") if ch.isprintable()).strip()[:120] or f"{kind}.{EXTENSIONS[mime]}"
            with self._lock:
                self.check_room(user_id, size)
                row = {"wallpaper_id": f"wp_{secrets.token_urlsafe(18)}", "user_id": user_id, "kind": kind, "mime": mime,
                       "size": size, "name": clean_name, "created_at": int(time.time())}
                final = self.path_for(row)
                os.replace(temp, final)
                os.chmod(final, 0o640)
                try:
                    with self._connect() as conn:
                        conn.execute("INSERT INTO wallpapers VALUES (:wallpaper_id,:user_id,:kind,:mime,:size,:name,:created_at)", row)
                except Exception:
                    final.unlink(missing_ok=True)
                    raise
            return self._public(row)
        finally:
            temp.unlink(missing_ok=True)

    def delete(self, user_id: int, wallpaper_id: str) -> bool:
        row = self.get(user_id, wallpaper_id)
        if not row:
            return False
        with self._connect() as conn:
            conn.execute("DELETE FROM wallpapers WHERE wallpaper_id=?", (wallpaper_id,))
        self.path_for(row).unlink(missing_ok=True)
        return True

    def prune(self, max_part_age: int = 3600) -> int:
        """Removes files without a record (e.g. after a user was deleted),
        records without a file, and stale partial uploads."""
        if not self.directory.is_dir():
            return 0
        with self._connect() as conn:
            rows = [dict(row) for row in conn.execute("SELECT wallpaper_id, mime FROM wallpapers")]
            known = {self.path_for(row).name for row in rows}
            for row in rows:
                if not self.path_for(row).exists():
                    conn.execute("DELETE FROM wallpapers WHERE wallpaper_id=?", (row["wallpaper_id"],))
        removed = 0
        now = time.time()
        for path in self.directory.iterdir():
            if not path.is_file() or path.name in known:
                continue
            if path.name.startswith(".upload-") and now - path.stat().st_mtime < max_part_age:
                continue
            path.unlink(missing_ok=True)
            removed += 1
        return removed
