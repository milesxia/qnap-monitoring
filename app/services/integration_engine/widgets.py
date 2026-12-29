"""What a connected service shows on the home page, in one shape for every service:
a few figures, who is watching, what is downloading, what was added last.

The pictures are fetched by the panel, never by the browser: the media server's key stays here, and the
page works from outside the home network. A picture is named by a token; only pictures that belong to the
newest reading of a service can be asked for.
"""
from __future__ import annotations

import hashlib
import re
import threading
import urllib.parse
from collections import OrderedDict
from typing import Any

from app.services.integration_engine.http import IntegrationError, join_url, request_bytes

MEDIA = {"emby", "jellyfin", "nextemby", "novaemby"}
# Where MoviePilot's posters come from; nothing else is fetched on its word.
POSTER_HOSTS = ("image.tmdb.org", ".doubanio.com")
MAX_IMAGE = 3_000_000
CACHE_BYTES = 24_000_000


def _number(value: Any) -> float | None:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _text(value: Any, limit: int = 200) -> str:
    return str(value).strip()[:limit] if value not in (None, "") else ""


def _stat(key: str, label: str, value: Any, unit: str = "") -> list[dict[str, Any]]:
    return [{"key": key, "label": label, "value": value, "unit": unit}] if _number(value) is not None else []


def _episode(season: Any, episode: Any) -> str:
    if _number(season) is not None and _number(episode) is not None:
        return f"S{int(season):02d}E{int(episode):02d}"
    return ""


def image_token(reference: str) -> str:
    return hashlib.sha256(reference.encode()).hexdigest()[:24]


class Pictures:
    """Which pictures may be asked for, and the last ones fetched."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._known: dict[str, dict[str, str]] = {}
        self._bytes: OrderedDict[tuple[str, str], tuple[str, bytes]] = OrderedDict()
        self._size = 0

    def allow(self, instance_id: str, references: list[str]) -> None:
        with self._lock:
            self._known[instance_id] = {image_token(item): item for item in references}

    def get(self, instance: dict[str, Any], token: str) -> tuple[str, bytes]:
        instance_id = str(instance["instance_id"])
        with self._lock:
            reference = self._known.get(instance_id, {}).get(token)
            cached = self._bytes.get((instance_id, token))
            if cached and reference:
                self._bytes.move_to_end((instance_id, token))
                return cached
        if not reference:
            raise IntegrationError("image_not_found", "没有这张图片。", 404)
        picture = self._fetch(instance, reference)
        with self._lock:
            self._bytes[(instance_id, token)] = picture
            self._size += len(picture[1])
            while self._size > CACHE_BYTES:
                self._size -= len(self._bytes.popitem(last=False)[1][1])
        return picture

    @staticmethod
    def _fetch(instance: dict[str, Any], reference: str) -> tuple[str, bytes]:
        settings = instance.get("settings") if isinstance(instance.get("settings"), dict) else {}
        credentials = instance.get("credentials") if isinstance(instance.get("credentials"), dict) else {}
        headers = {"Accept": "image/avif,image/webp,image/jpeg,image/png"}
        if reference.startswith("item:"):
            from app.services.integration_engine.adapters import ADAPTERS
            from app.services.integration_engine.catalog import get_provider
            base = str(instance.get("base_url") or "").rstrip("/")
            prefix = getattr(ADAPTERS.get(get_provider(str(instance.get("provider_id") or "emby")).adapter), "_prefix", {}).get(base, "")
            url = join_url(base + prefix,
                           f"/Items/{urllib.parse.quote(reference[5:], safe='')}/Images/Primary") + "?maxHeight=330&quality=85"
            headers["X-Emby-Token"] = str(credentials.get("api_key") or credentials.get("token") or "")
            verify = bool(settings.get("verify_tls", True))
        elif reference.startswith(("path:/", "subsonic:")):
            from app.services.integration_engine.adapters import ADAPTERS
            from app.services.integration_engine.catalog import get_provider
            adapter = ADAPTERS[get_provider(str(instance["provider_id"])).adapter]
            base, verify = str(instance.get("base_url") or "").rstrip("/"), bool(settings.get("verify_tls", True))
            if reference.startswith("subsonic:"):
                url = join_url(base, "/rest/getCoverArt") + "?" + urllib.parse.urlencode({"id": reference[9:], "size": 240, **adapter.sign(instance)})
            else:
                path, _, query = reference[5:].partition("?")
                url = join_url(base, path) + (f"?{query}" if query else "")
                headers.update({key: value for key, value in adapter.headers(instance).items() if key.lower() != "accept"})
        else:
            url, verify = reference, True
        _, answer, body = request_bytes(url, headers=headers, timeout=10, verify_tls=verify, max_bytes=MAX_IMAGE)
        kind = next((value for key, value in answer.items() if key.lower() == "content-type"), "").split(";")[0].strip().lower()
        if kind not in {"image/jpeg", "image/png", "image/webp", "image/avif", "image/gif"}:
            raise IntegrationError("image_not_found", "没有这张图片。", 404)
        return kind, body


def poster_reference(url: Any) -> str:
    """An outside poster the panel is willing to fetch, in a small size; empty for anything else."""
    text = _text(url, 500)
    parsed = urllib.parse.urlsplit(text)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not any(host == item or (item.startswith(".") and host.endswith(item)) for item in POSTER_HOSTS):
        return ""
    return re.sub(r"/t/p/(?:original|w\d+)/", "/t/p/w185/", text) if host == "image.tmdb.org" else text


class _Builder:
    def __init__(self, data: dict[str, Any]):
        self.data = data
        self.references: list[str] = []

    def picture(self, reference: str) -> str | None:
        if not reference:
            return None
        self.references.append(reference)
        return image_token(reference)

    def rows(self, key: str, limit: int) -> list[dict[str, Any]]:
        value = self.data.get(key)
        return [item for item in value[:limit] if isinstance(item, dict)] if isinstance(value, list) else []

    # --------------------------------------------- services whose adapter wrote the panel
    def panel(self) -> dict[str, Any]:
        found = self.data["panel"]
        result = {**found, "stats": [item for item in found.get("stats") or [] if isinstance(item, dict) and _number(item.get("value")) is not None]}
        for name, limit in (("sessions", 6), ("transfers", 8), ("posters", 12), ("rows", 16), ("notes", 6)):
            rows = [dict(item) for item in (found.get(name) or [])[:limit] if isinstance(item, dict)]
            for row in rows:
                reference = _text(row.pop("image_ref", ""), 500)
                if name in {"sessions", "transfers", "posters"}:
                    row["image"] = self.picture(reference if reference.startswith(("path:/", "subsonic:")) else poster_reference(reference))
                if name == "sessions":
                    runtime, place = _number(row.get("runtime_seconds")), _number(row.get("position_seconds"))
                    row["percent"] = round(min(100.0, place * 100 / runtime), 1) if runtime and place is not None else None
            result[name] = rows
        return result

    # ------------------------------------------------------------- media servers
    def media(self) -> dict[str, Any]:
        data = self.data
        counts = data.get("media_counts") if isinstance(data.get("media_counts"), dict) else {}
        sessions = []
        for item in self.rows("playing", 6):
            series, name = _text(item.get("series")), _text(item.get("item") or item.get("title"))
            runtime, position = _number(item.get("runtime_seconds")), _number(item.get("position_seconds"))
            sessions.append({
                "title": series or name, "subtitle": " · ".join(part for part in (_episode(item.get("season"), item.get("episode")), name if series else "") if part),
                "user": _text(item.get("user"), 60), "device": _text(item.get("device") or item.get("player"), 60),
                "percent": round(min(100.0, position * 100 / runtime), 1) if runtime and position is not None else None,
                "position_seconds": position, "runtime_seconds": runtime, "paused": item.get("paused") is True, "transcoding": item.get("transcoding") is True,
                "image": self.picture(f"item:{item['image_id']}" if item.get("image_id") else ""),
            })
        posters = [{"title": _text(item.get("name")), "subtitle": _text(item.get("year")), "image": self.picture(f"item:{item['id']}")}
                   for item in self.rows("latest", 12) if item.get("id") and item.get("has_image")]
        return {
            "kind": "media", "sessions": sessions, "posters": posters, "posters_label": "最近入库", "empty": "现在没有人在看",
            "stats": [*_stat("movies", "电影", counts.get("MovieCount")), *_stat("series", "剧集", counts.get("SeriesCount")),
                      *_stat("episodes", "单集", counts.get("EpisodeCount")), *(_stat("songs", "歌曲", counts.get("SongCount")) if counts.get("SongCount") else []),
                      *_stat("users", "用户", data.get("user_count")), *_stat("active_sessions", "正在播放", data.get("active_sessions"))],
        }

    # --------------------------------------------------------------- MoviePilot
    def moviepilot(self) -> dict[str, Any]:
        data = self.data
        transfers = []
        for item in self.rows("downloads", 6):
            media = item.get("media") if isinstance(item.get("media"), dict) else {}
            title = _text(media.get("title") or item.get("title") or item.get("name"))
            transfers.append({"title": title, "subtitle": _text(" ".join(part for part in (_text(media.get("season")), _text(media.get("episode"))) if part)
                                                                or item.get("season_episode")),
                              "percent": _number(item.get("progress")), "speed_text": _text(item.get("dlspeed"), 24), "eta_text": _text(item.get("left_time"), 24),
                              "paused": _text(item.get("state")).lower() in {"paused", "stopped"}, "image": self.picture(poster_reference(media.get("image")))})
        posters = []
        for item in self.rows("subscriptions", 12):
            total, lack = _number(item.get("total_episode")), _number(item.get("lack_episode"))
            season = _number(item.get("season"))
            detail = f"第 {int(season)} 季" if season else _text(item.get("year"))
            if total and lack is not None:
                detail = f"{int(total - lack)}/{int(total)} 集"
            posters.append({"title": _text(item.get("name")), "subtitle": detail, "image": self.picture(poster_reference(item.get("poster")))})
        history = data.get("transfer_history")
        history = history.get("data", history) if isinstance(history, dict) else history
        history = history.get("list") if isinstance(history, dict) else history
        notes = [{"title": _text(item.get("title")), "subtitle": " ".join(part for part in (_text(item.get("seasons")), _text(item.get("episodes"))) if part),
                  "time": _text(item.get("date"), 30), "tone": "ok" if item.get("status") in (True, 1) else "bad"}
                 for item in (history if isinstance(history, list) else [])[:5] if isinstance(item, dict)]
        storage = data.get("storage") if isinstance(data.get("storage"), dict) else {}
        used, total = _number(storage.get("used_storage")), _number(storage.get("total_storage"))
        return {
            "kind": "moviepilot", "transfers": transfers, "posters": posters, "posters_label": "正在订阅", "notes": notes, "notes_label": "最近整理",
            "empty": "现在没有下载任务", "storage": {"used": used, "total": total} if used is not None and total else None,
            "stats": [*_stat("movies", "电影", data.get("movie_count")), *_stat("series", "剧集", data.get("tv_count")), *_stat("episodes", "单集", data.get("episode_count")),
                      *_stat("subscriptions", "订阅", data.get("subscribe_count")), *_stat("downloads", "下载中", data.get("download_count")),
                      *_stat("queue", "整理队列", data.get("transfer_queue_count"))],
        }

    # -------------------------------------------------------------- downloaders
    def transmission(self) -> dict[str, Any]:
        rows = []
        for item in self.rows("torrents", 200):
            status, done = item.get("status"), _number(item.get("percentDone"))
            rows.append({"title": _text(item.get("name")), "percent": round(done * 100, 1) if done is not None else None, "down": item.get("rateDownload") or 0,
                         "up": item.get("rateUpload") or 0, "eta": item.get("eta") if _number(item.get("eta")) and item["eta"] > 0 else None,
                         "paused": status == 0, "seeding": status in (5, 6), "action": {"ids": [item.get("id")]}})
        return self._downloads(rows, self.data)

    def qbittorrent(self) -> dict[str, Any]:
        rows = []
        for item in self.rows("torrents", 200):
            state, done = _text(item.get("state")), _number(item.get("progress"))
            rows.append({"title": _text(item.get("name")), "percent": round(done * 100, 1) if done is not None else None, "down": item.get("dlspeed") or 0,
                         "up": item.get("upspeed") or 0, "eta": item.get("eta") if _number(item.get("eta")) and 0 < item["eta"] < 8_640_000 else None,
                         "paused": state.startswith(("paused", "stopped")), "seeding": state.endswith("UP"), "action": {"hashes": [item.get("hash")]}})
        return self._downloads(rows, self.data)

    @staticmethod
    def _downloads(rows: list[dict[str, Any]], data: dict[str, Any]) -> dict[str, Any]:
        unfinished = [row for row in rows if not row["seeding"] and (row["percent"] or 0) < 100]
        # What moves comes first, then what still has to be downloaded.
        shown = sorted([row for row in rows if row["down"] or row["up"] or row in unfinished], key=lambda row: (not row["down"], row["seeding"], -(row["down"] + row["up"])))
        return {
            "kind": "download", "transfers": shown[:6], "empty": "现在没有传输",
            "stats": [*_stat("down", "下载", data.get("download_speed"), "B/s"), *_stat("up", "上传", data.get("upload_speed"), "B/s"),
                      *_stat("downloading", "下载中", sum(1 for row in unfinished if not row["paused"])), *_stat("seeding", "做种", sum(1 for row in rows if row["seeding"])),
                      *_stat("total", "全部", data.get("torrent_count"))],
        }


def build(provider_id: str, data: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
    """(what the home page shows, the pictures it may ask for); None for a service without a card of its own."""
    builder = _Builder(data)
    if isinstance(data.get("panel"), dict):
        return builder.panel(), builder.references
    make = {**{key: builder.media for key in MEDIA}, "moviepilot_v3": builder.moviepilot,
            "transmission": builder.transmission, "qbittorrent": builder.qbittorrent}.get(provider_id)
    if make is None or not data:
        return None, []
    return make(), builder.references
