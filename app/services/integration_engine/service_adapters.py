"""Adapters for the services that get a panel on the home page.

Every adapter answers with a few plain fields (for cards and alerts) and a "panel": the figures, lists and
pictures the home page draws, in one shape for all of them:

  stats   [{key, label, value, unit}]                       a row of figures
  sessions/transfers/posters/notes                          see widgets.py
  rows    [{title, subtitle, value, tone, percent}]         one line per thing (a disk, a storage, a monitor)
  spark   {label, values, second}                           a small chart
  empty   what to say when there is nothing to list
  private True when the lists name people or files; guests and wall screens then get the figures only

A picture is a reference such as "path:/api/v3/mediacover/12/poster-250.jpg"; widgets.py turns it into a token.
The request formats were read from each project's own source, not guessed.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from app.services.integration_engine.http import IntegrationError, basic_auth, join_url, parse_xml, request_bytes, request_json, request_text

BIG = 12_000_000


def number(value: Any) -> float | int | None:
    """A figure, also when the service sends it as text."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return value
    try:
        result = float(str(value).strip().rstrip("%"))
    except ValueError:
        return None
    return int(result) if result.is_integer() else result


def text(value: Any, limit: int = 160) -> str:
    return str(value).strip()[:limit] if value not in (None, "") else ""


def stat(key: str, label: str, value: Any, unit: str = "") -> dict[str, Any]:
    return {"key": key, "label": label, "value": number(value), "unit": unit}


def share(part: Any, whole: Any) -> float | None:
    part, whole = number(part), number(whole)
    return round(max(0.0, min(100.0, part * 100 / whole)), 1) if part is not None and whole else None


def when(value: Any) -> float | None:
    """Seconds since 1970 from a number or an ISO date."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value / 1000 if value > 10_000_000_000 else float(value) or None
    match = re.match(r"^(\d{4}-\d\d-\d\d)[T ](\d\d:\d\d:\d\d)(?:\.\d+)?\s*(Z|[+-]\d\d:?\d\d)?", str(value or ""))
    if not match:
        return None
    zone = (match.group(3) or "+00:00").replace("Z", "+00:00")
    zone = zone if ":" in zone else zone[:3] + ":" + zone[3:]
    try:
        return datetime.fromisoformat(f"{match.group(1)}T{match.group(2)}{zone}").timestamp()
    except ValueError:
        return None


def span(value: Any) -> int | None:
    """Seconds from "1.02:03:04", "2:03:04" or "00:12:34"."""
    match = re.match(r"^(?:(\d+)[.:](?=\d+:\d+:\d+))?(\d+):(\d\d):(\d\d)", str(value or ""))
    if not match:
        return None
    days, hours, minutes, seconds = (int(part or 0) for part in match.groups())
    return (days * 86400 + hours * 3600 + minutes * 60 + seconds) or None


class Service:
    """What the adapters below share: addresses, keys and one way to ask."""
    adapter_id = "service"

    def __init__(self) -> None:
        self._kept: dict[str, tuple[float, Any]] = {}

    def action(self, instance: dict[str, Any], action: str, payload: dict[str, Any]) -> dict[str, Any]:
        raise IntegrationError("action_not_supported", "这个集成不支持请求的操作。", 400)

    def forget(self, instance_id: str) -> None:
        self._kept = {key: value for key, value in self._kept.items() if not key.startswith(f"{instance_id}|")}

    @staticmethod
    def secret(instance: dict[str, Any], *names: str) -> str:
        creds = instance.get("credentials") if isinstance(instance.get("credentials"), dict) else {}
        return next((str(creds[name]).strip() for name in names if str(creds.get(name) or "").strip()), "")

    @staticmethod
    def setting(instance: dict[str, Any], name: str, default: Any = None) -> Any:
        value = instance.get("settings") if isinstance(instance.get("settings"), dict) else {}
        return value.get(name, default)

    def options(self, instance: dict[str, Any]) -> dict[str, Any]:
        wanted = number(self.setting(instance, "timeout_seconds", 8)) or 8
        return {"timeout": max(2.0, min(float(wanted), 30.0)), "verify_tls": bool(self.setting(instance, "verify_tls", True))}

    @staticmethod
    def base(instance: dict[str, Any]) -> str:
        value = str(instance.get("base_url") or "").rstrip("/")
        if not value:
            raise IntegrationError("base_url_required", "需要填写服务地址。", 422)
        return value

    def headers(self, instance: dict[str, Any]) -> dict[str, str]:
        return {}

    def ask(self, instance: dict[str, Any], path: str, *, query: dict[str, Any] | None = None, method: str = "GET", data: Any = None,
            headers: dict[str, str] | None = None) -> Any:
        return request_json(self.base(instance), path, method=method, data=data, query=query, max_bytes=BIG,
                            headers={**self.headers(instance), **(headers or {})}, **self.options(instance))

    def maybe(self, instance: dict[str, Any], path: str, kind: type = dict, **options: Any) -> Any:
        """For figures the panel can do without: None when the service refuses, or answers with something else."""
        try:
            found = self.ask(instance, path, **options)
        except IntegrationError:
            return None
        return found if isinstance(found, kind) else None

    def keep(self, instance: dict[str, Any], name: str, seconds: float, make: Callable[[], Any]) -> Any:
        """Slow or large answers, and sign-ins, are asked for again only after a while."""
        # The address and keys belong to the name: a trial with a new key never meets the old answer.
        about = json.dumps([instance.get("base_url"), instance.get("credentials")], sort_keys=True, default=str)
        key = f"{instance.get('instance_id') or 'trial'}|{name}|{hashlib.sha256(about.encode()).hexdigest()[:16]}"
        found = self._kept.get(key)
        if found and time.monotonic() - found[0] < seconds:
            return found[1]
        value = make()
        if len(self._kept) > 200:
            self._kept.clear()
        self._kept[key] = (time.monotonic(), value)
        return value

    def signed_in(self, instance: dict[str, Any], login: Callable[[], Any], call: Callable[[Any], Any], seconds: float = 1800) -> Any:
        """Uses a kept sign-in and renews it once when the service no longer accepts it."""
        try:
            return call(self.keep(instance, "login", seconds, login))
        except IntegrationError as exc:
            if getattr(exc, "upstream_status", None) not in {401, 403} and exc.code != "authentication_failed":
                raise
            self._kept = {key: value for key, value in self._kept.items() if not key.startswith(f"{instance.get('instance_id') or 'trial'}|login|")}
            return call(self.keep(instance, "login", seconds, login))

    @staticmethod
    def need(value: str, message: str, code: str = "api_key_required") -> str:
        if not value:
            raise IntegrationError(code, message, 422)
        return value


# ------------------------------------------------------------------ Sonarr, Radarr, Lidarr, Readarr
class ServarrAdapter(Service):
    adapter_id = "servarr"
    # provider: API version, what the library is made of, what a queue record should bring along
    KINDS = {
        "sonarr": ("v3", "series", "剧集", {"includeSeries": "true", "includeEpisode": "true"}),
        "radarr": ("v3", "movie", "电影", {"includeMovie": "true"}),
        "lidarr": ("v1", "artist", "艺术家", {"includeArtist": "true", "includeAlbum": "true"}),
        "readarr": ("v1", "author", "作者", {"includeAuthor": "true", "includeBook": "true"}),
    }

    def headers(self, instance: dict[str, Any]) -> dict[str, str]:
        return {"X-Api-Key": self.need(self.secret(instance, "api_key", "token"), "需要 API 密钥。")}

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        provider = str(instance.get("provider_id"))
        version, kind, label, extra = self.KINDS[provider]
        root = f"/api/{version}"
        status = self.ask(instance, f"{root}/system/status")
        queue = self.maybe(instance, f"{root}/queue", query={"page": 1, "pageSize": 50, **extra}) or {}
        missing = self.keep(instance, "missing", 300, lambda: self.maybe(instance, f"{root}/wanted/missing", query={"page": 1, "pageSize": 1}) or {})
        library = self.keep(instance, "library", 600, lambda: self._library(self.maybe(instance, f"{root}/{kind}", list), kind))
        problems = [item for item in self.maybe(instance, f"{root}/health", list) or [] if isinstance(item, dict)]
        records = [item for item in queue.get("records") or [] if isinstance(item, dict)]
        transfers = [self._transfer(item) for item in records[:8]]
        coming = self.keep(instance, "calendar", 900, lambda: self._coming(instance, provider, root)) if provider in {"sonarr", "radarr"} else []
        waiting = number(queue.get("totalRecords")) or len(records)
        return {
            "health": "ok", "version": status.get("version"), "library_count": library.get("count"), "queue_count": waiting,
            "missing_count": number(missing.get("totalRecords")), "problem_count": len(problems),
            "panel": {"kind": "service", "transfers": transfers, "posters": coming, "posters_label": "接下来两周", "empty": "下载队列是空的",
                      "rows": [{"title": text(item.get("message")), "tone": "bad" if item.get("type") == "error" else "warn"} for item in problems[:3]],
                      "rows_label": "需要处理",
                      "stats": [stat("library", label, library.get("count")), stat("files", "已有文件", library.get("files")),
                                stat("missing", "缺少", missing.get("totalRecords")), stat("downloads", "下载中", waiting), stat("size", "占用", library.get("size"), "B")]},
        }

    @staticmethod
    def _library(value: Any, kind: str) -> dict[str, Any]:
        if not isinstance(value, list):
            return {}
        details = [item.get("statistics") if isinstance(item.get("statistics"), dict) else item for item in value if isinstance(item, dict)]
        counted = {"series": "episodeFileCount", "movie": "movieFileCount", "artist": "trackFileCount", "author": "bookFileCount"}[kind]
        files = sum(number(item.get(counted)) or 0 for item in details)
        if kind == "movie" and not files:  # before Radarr 5 a film only said whether it has a file
            files = sum(1 for item in value if isinstance(item, dict) and item.get("hasFile"))
        return {"count": len(value), "files": files, "size": sum(number(item.get("sizeOnDisk")) or 0 for item in details)}

    @staticmethod
    def _transfer(item: dict[str, Any]) -> dict[str, Any]:
        size, left = number(item.get("size")), number(item.get("sizeleft"))
        subject = next((item[key] for key in ("series", "movie", "artist", "author") if isinstance(item.get(key), dict)), {})
        episode = item.get("episode") if isinstance(item.get("episode"), dict) else {}
        album = item.get("album") or item.get("book")
        detail = ""
        if number(episode.get("seasonNumber")) is not None:
            detail = f"S{int(episode['seasonNumber']):02d}E{int(number(episode.get('episodeNumber')) or 0):02d}"
        elif isinstance(album, dict):
            detail = text(album.get("title"))
        state = text(item.get("status")).lower()
        return {"title": text(subject.get("title") or subject.get("artistName") or subject.get("authorName") or item.get("title")), "subtitle": detail,
                "percent": share((size or 0) - (left or 0), size), "eta": span(item.get("timeleft")), "paused": state == "paused",
                "active": state == "downloading", "warn": text(item.get("trackedDownloadStatus")).lower() in {"warning", "error"}}

    def _coming(self, instance: dict[str, Any], provider: str, root: str) -> list[dict[str, Any]]:
        now = datetime.now(timezone.utc)
        found = self.maybe(instance, f"{root}/calendar", list, query={"start": now.strftime("%Y-%m-%d"), "end": (now + timedelta(days=14)).strftime("%Y-%m-%d"),
                                                               "includeSeries": "true", "unmonitored": "false"})
        posters = []
        for item in found if isinstance(found, list) else []:
            if not isinstance(item, dict):
                continue
            if provider == "sonarr":
                series = item.get("series") if isinstance(item.get("series"), dict) else {}
                number_of = item.get("seriesId") or series.get("id")
                title, day = text(series.get("title")), when(item.get("airDateUtc"))
                detail = f"S{int(number(item.get('seasonNumber')) or 0):02d}E{int(number(item.get('episodeNumber')) or 0):02d}"
            else:
                number_of, title, detail = item.get("id"), text(item.get("title")), ""
                days = [value for value in (when(item.get(key)) for key in ("digitalRelease", "physicalRelease", "inCinemas")) if value and value >= now.timestamp() - 86400]
                day = min(days) if days else None
            if title:
                posters.append({"title": title, "subtitle": detail, "time": day,
                                "image_ref": f"path:{root}/mediacover/{int(number_of)}/poster-250.jpg" if number(number_of) else ""})
        return sorted(posters, key=lambda row: row["time"] or 0)[:12]


class ProwlarrAdapter(Service):
    adapter_id = "prowlarr"

    def headers(self, instance: dict[str, Any]) -> dict[str, str]:
        return {"X-Api-Key": self.need(self.secret(instance, "api_key", "token"), "需要 API 密钥。")}

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        status = self.ask(instance, "/api/v1/system/status")
        indexers = [item for item in self.ask(instance, "/api/v1/indexer") or [] if isinstance(item, dict)]
        blocked = {item.get("indexerId"): item for item in self.maybe(instance, "/api/v1/indexerstatus", list) or [] if isinstance(item, dict)}
        figures = self.keep(instance, "stats", 300, lambda: self.maybe(instance, "/api/v1/indexerstats") or {})
        used = [item for item in figures.get("indexers") or [] if isinstance(item, dict)]
        failing = [item for item in indexers if item.get("enable") and item.get("id") in blocked]
        rows = [{"title": text(item.get("name")), "value": "暂时停用", "tone": "bad"} for item in failing]
        rows += [{"title": text(item.get("indexerName")), "value": number(item.get("numberOfQueries")), "suffix": "次查询"}
                 for item in sorted(used, key=lambda item: -(number(item.get("numberOfQueries")) or 0))]
        return {"health": "ok", "version": status.get("version"), "library_count": len(indexers), "problem_count": len(failing),
                "panel": {"kind": "service", "rows": rows[:8], "rows_label": "索引器", "empty": "还没有添加索引器",
                          "stats": [stat("indexers", "索引器", sum(1 for item in indexers if item.get("enable"))), stat("problems", "异常", len(failing)),
                                    stat("queries", "查询", sum(number(item.get("numberOfQueries")) or 0 for item in used)),
                                    stat("grabs", "抓取", sum(number(item.get("numberOfGrabs")) or 0 for item in used))]}}


class JackettAdapter(Service):
    adapter_id = "jackett"
    TYPES = {"public": "公开", "private": "私有", "semi-private": "半公开"}

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        key = self.need(self.secret(instance, "api_key", "token"), "需要 Jackett 的 API Key。")
        raw = request_text(self.base(instance), "/api/v2.0/indexers/all/results/torznab/api", max_bytes=BIG,
                           query={"apikey": key, "t": "indexers", "configured": "true"}, **self.options(instance))
        root = parse_xml(raw)
        if root.tag == "error":
            raise IntegrationError("authentication_failed", "Jackett 不接受这个 API Key。", 401)
        found = [{"title": text(node.findtext("title")), "kind": text(node.findtext("type"))} for node in root.findall("indexer")]
        return {"health": "ok", "library_count": len(found),
                "panel": {"kind": "service", "rows": [{"title": item["title"], "value": self.TYPES.get(item["kind"], "")} for item in found[:8]],
                          "rows_label": "已配置的索引器", "empty": "还没有配置索引器",
                          "stats": [stat("indexers", "索引器", len(found)), stat("private", "私有", sum(1 for item in found if item["kind"] != "public")),
                                    stat("public", "公开", sum(1 for item in found if item["kind"] == "public"))]}}


class SeerrAdapter(Service):
    """Jellyseerr, Overseerr and their successor Seerr."""
    adapter_id = "jellyseerr"
    REQUEST = {1: "待审批", 2: "已批准", 3: "已拒绝", 4: "失败", 5: "已完成"}

    def headers(self, instance: dict[str, Any]) -> dict[str, str]:
        return {"X-Api-Key": self.need(self.secret(instance, "api_key", "token"), "需要 API 密钥。")}

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        status = self.ask(instance, "/api/v1/status")
        counts = self.ask(instance, "/api/v1/request/count")
        latest = self.maybe(instance, "/api/v1/request", query={"take": 10, "skip": 0, "sort": "added"}) or {}
        posters = []
        for item in latest.get("results") or []:
            media = item.get("media") if isinstance(item, dict) and isinstance(item.get("media"), dict) else {}
            kind, tmdb = item.get("type"), number(media.get("tmdbId"))
            if kind not in {"movie", "tv"} or not tmdb:
                continue
            about = self.keep(instance, f"title:{kind}:{int(tmdb)}", 86400, lambda kind=kind, tmdb=tmdb: self.maybe(instance, f"/api/v1/{kind}/{int(tmdb)}") or {})
            title = text(about.get("title") or about.get("name"))
            if title:
                state = "已入库" if media.get("status") == 5 else self.REQUEST.get(item.get("status"), "")
                posters.append({"title": title, "subtitle": state, "image_ref": f"https://image.tmdb.org/t/p/w185{about['posterPath']}" if about.get("posterPath") else ""})
        return {"health": "ok", "version": status.get("version"), "pending_count": number(counts.get("pending")), "request_count": number(counts.get("total")),
                "panel": {"kind": "service", "posters": posters, "posters_label": "最近的请求", "empty": "还没有人提出请求",
                          "stats": [stat("pending", "待审批", counts.get("pending")), stat("processing", "处理中", counts.get("processing")),
                                    stat("available", "已入库", counts.get("available")), stat("total", "全部", counts.get("total"))]}}


# ------------------------------------------------------------------ music and books
class SubsonicAdapter(Service):
    """Navidrome and every other server with the Subsonic interface, such as QM-Music."""
    adapter_id = "subsonic"

    def sign(self, instance: dict[str, Any], plain: bool = False) -> dict[str, str]:
        user, password = self.secret(instance, "username"), self.secret(instance, "password")
        if not user or not password:
            raise IntegrationError("credentials_required", "需要用户名和密码。", 422)
        salt = secrets.token_hex(8)
        proof = {"p": "enc:" + password.encode().hex()} if plain else {"t": hashlib.md5((password + salt).encode()).hexdigest(), "s": salt}  # noqa: S324 - the protocol's own scheme
        return {"u": user, "v": "1.16.1", "c": "qnap-monitoring", "f": "json", **proof}

    def rest(self, instance: dict[str, Any], method: str, query: dict[str, Any] | None = None) -> dict[str, Any]:
        for plain in (False, True):
            answer = self.ask(instance, f"/rest/{method}", query={**(query or {}), **self.sign(instance, plain)})
            body = answer.get("subsonic-response") if isinstance(answer, dict) else None
            if not isinstance(body, dict):
                raise IntegrationError("invalid_upstream_json", "这个地址没有 Subsonic 接口。")
            if body.get("status") == "ok":
                return body
            code = number((body.get("error") or {}).get("code"))
            if code == 41 and not plain:  # "token authentication not supported"
                continue
            if code in {40, 41, 44}:
                raise IntegrationError("authentication_failed", "用户名或密码不对。", 401)
            raise IntegrationError("upstream_api_error", "服务的接口返回了错误。")
        raise IntegrationError("authentication_failed", "用户名或密码不对。", 401)

    def _maybe_rest(self, instance: dict[str, Any], method: str, query: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            return self.rest(instance, method, query)
        except IntegrationError:
            return {}

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        hello = self.rest(instance, "ping")
        playing = (self._maybe_rest(instance, "getNowPlaying").get("nowPlaying") or {}).get("entry") or []
        artists = self.keep(instance, "artists", 600, lambda: self._artists(self._maybe_rest(instance, "getArtists")))
        scan = self._maybe_rest(instance, "getScanStatus").get("scanStatus") or {}
        albums = self.keep(instance, "albums", 300, lambda: (self._maybe_rest(instance, "getAlbumList2", {"type": "newest", "size": 12}).get("albumList2") or {}).get("album") or [])
        sessions = []
        for item in playing if isinstance(playing, list) else [playing]:
            # A server without a position only knows that something was played some minutes ago.
            if not isinstance(item, dict) or (number(item.get("minutesAgo")) or 0) > 10:
                continue
            place = number(item.get("positionMs"))
            sessions.append({"title": text(item.get("title")), "subtitle": " · ".join(part for part in (text(item.get("artist")), text(item.get("album"))) if part),
                             "user": text(item.get("username"), 60), "device": text(item.get("playerName"), 60), "runtime_seconds": number(item.get("duration")),
                             "position_seconds": place / 1000 if place else None, "paused": item.get("state") == "paused", "music": True,
                             "image_ref": f"subsonic:{item['coverArt']}" if item.get("coverArt") else ""})
        posters = [{"title": text(item.get("name") or item.get("title")), "subtitle": text(item.get("artist")), "image_ref": f"subsonic:{item['coverArt']}" if item.get("coverArt") else ""}
                   for item in albums if isinstance(item, dict)]
        return {"health": "ok", "version": hello.get("serverVersion") or hello.get("version"), "active_sessions": len(sessions), "song_count": number(scan.get("count")),
                "panel": {"kind": "music", "sessions": sessions, "posters": posters, "posters_label": "最近添加的专辑", "square": True, "empty": "现在没有人在听",
                          "stats": [stat("songs", "歌曲", scan.get("count")), stat("albums", "专辑", artists.get("albums")), stat("artists", "艺术家", artists.get("artists")),
                                    stat("active_sessions", "正在播放", len(sessions))]}}

    @staticmethod
    def _artists(body: dict[str, Any]) -> dict[str, int]:
        found = [artist for index in (body.get("artists") or {}).get("index") or [] if isinstance(index, dict) for artist in index.get("artist") or [] if isinstance(artist, dict)]
        return {"artists": len(found), "albums": sum(int(number(item.get("albumCount")) or 0) for item in found)} if found else {}


class AudiobookshelfAdapter(Service):
    adapter_id = "audiobookshelf"

    def headers(self, instance: dict[str, Any]) -> dict[str, str]:
        return {"Authorization": "Bearer " + self.need(self.secret(instance, "token", "api_key"), "需要 Audiobookshelf 的 API 密钥。", "token_required")}

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        libraries = [item for item in (self.ask(instance, "/api/libraries").get("libraries") or []) if isinstance(item, dict)]
        online = self.maybe(instance, "/api/users/online") or {}
        figures = self.keep(instance, "stats", 600, lambda: [{"kind": item.get("mediaType"), **(self.maybe(instance, f"/api/libraries/{item.get('id')}/stats") or {})} for item in libraries[:8]])
        newest = self.keep(instance, "newest", 300, lambda: self._newest(instance, libraries))
        sessions = [{"title": text(item.get("displayTitle")), "subtitle": text(item.get("displayAuthor")), "user": "",
                     "device": text((item.get("deviceInfo") or {}).get("clientName") or (item.get("deviceInfo") or {}).get("browserName"), 60),
                     "runtime_seconds": number(item.get("duration")), "position_seconds": number(item.get("currentTime")), "music": True,
                     "image_ref": self._cover(item.get("libraryItemId"))}
                    for item in online.get("openSessions") or [] if isinstance(item, dict) and time.time() - (when(item.get("updatedAt")) or 0) < 900]

        def total(kind: str) -> int:
            return sum(int(number(item.get("totalItems")) or 0) for item in figures if item.get("kind") == kind)

        length = sum(number(item.get("totalDuration")) or 0 for item in figures)
        return {"health": "ok", "library_count": len(libraries), "active_sessions": len(sessions),
                "panel": {"kind": "music", "sessions": sessions, "posters": newest, "posters_label": "最近添加", "square": True, "empty": "现在没有人在听",
                          "stats": [stat("books", "有声书", total("book")), stat("podcasts", "播客", total("podcast")), stat("hours", "总时长", round(length / 3600), "h"),
                                    stat("size", "占用", sum(number(item.get("totalSize")) or 0 for item in figures), "B"), stat("active_sessions", "正在播放", len(sessions))]}}

    @staticmethod
    def _cover(item: Any) -> str:
        return f"path:/api/items/{item}/cover?width=240" if re.fullmatch(r"[A-Za-z0-9_-]{6,64}", str(item or "")) else ""

    def _newest(self, instance: dict[str, Any], libraries: list[dict[str, Any]]) -> list[dict[str, Any]]:
        rows = []
        for library in libraries[:4]:
            found = self.maybe(instance, f"/api/libraries/{library.get('id')}/items", query={"sort": "addedAt", "desc": 1, "limit": 12, "minified": 1}) or {}
            for item in found.get("results") or []:
                media = item.get("media") if isinstance(item, dict) and isinstance(item.get("media"), dict) else {}
                about = media.get("metadata") if isinstance(media.get("metadata"), dict) else {}
                rows.append((number(item.get("addedAt")) or 0, {"title": text(about.get("title")), "subtitle": text(about.get("authorName") or about.get("author")),
                                                                 "image_ref": self._cover(item.get("id")) if media.get("coverPath") else ""}))
        return [row for _, row in sorted(rows, key=lambda pair: -pair[0])][:12]


class PlexAdapter(Service):
    adapter_id = "plex"

    def headers(self, instance: dict[str, Any]) -> dict[str, str]:
        return {"Accept": "application/xml", "X-Plex-Token": self.need(self.secret(instance, "token", "api_key"), "需要 Plex 令牌。", "token_required")}

    def xml(self, instance: dict[str, Any], path: str) -> Any:
        return parse_xml(request_text(self.base(instance), path, headers=self.headers(instance), max_bytes=BIG, **self.options(instance)))

    @staticmethod
    def _thumb(node: Any, *names: str) -> str:
        value = next((node.attrib[name] for name in names if node.attrib.get(name)), "")
        return f"path:{value}" if re.fullmatch(r"/library/metadata/\d+/(?:thumb|art)/\d+", value) else ""

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        identity = self.xml(instance, "/identity")
        libraries = [node.attrib for node in self.xml(instance, "/library/sections").findall("Directory")]
        playing = []
        for node in self.xml(instance, "/status/sessions"):
            if node.tag not in {"Video", "Track"}:
                continue
            user, player = node.find("User"), node.find("Player")
            transcode = node.find("TranscodeSession")
            series = node.attrib.get("grandparentTitle")
            season, episode = node.attrib.get("parentIndex"), node.attrib.get("index")
            playing.append({"title": text(series or node.attrib.get("title")),
                            "subtitle": " · ".join(part for part in (f"S{int(season):02d}E{int(episode):02d}" if series and node.tag == "Video" and str(season).isdigit() and str(episode).isdigit() else "",
                                                                      text(node.attrib.get("title")) if series else "") if part),
                            "user": text(user.attrib.get("title"), 60) if user is not None else "", "device": text(player.attrib.get("title"), 60) if player is not None else "",
                            "runtime_seconds": (number(node.attrib.get("duration")) or 0) / 1000 or None, "position_seconds": (number(node.attrib.get("viewOffset")) or 0) / 1000,
                            "paused": player is not None and player.attrib.get("state") == "paused", "transcoding": transcode is not None and transcode.attrib.get("videoDecision") == "transcode",
                            "image_ref": self._thumb(node, "grandparentThumb", "parentThumb", "thumb")})
        newest = self.keep(instance, "newest", 300, lambda: self._newest(instance))
        return {"health": "ok", "version": identity.attrib.get("version"), "library_count": len(libraries), "active_sessions": len(playing),
                "panel": {"kind": "media", "sessions": playing, "posters": newest, "posters_label": "最近入库", "empty": "现在没有人在看",
                          "stats": [stat("libraries", "媒体库", len(libraries)), stat("active_sessions", "正在播放", len(playing)),
                                    stat("transcoding", "转码", sum(1 for item in playing if item["transcoding"]))]}}

    def _newest(self, instance: dict[str, Any]) -> list[dict[str, Any]]:
        try:
            root = self.xml(instance, "/library/recentlyAdded?X-Plex-Container-Start=0&X-Plex-Container-Size=12")
        except IntegrationError:
            return []
        return [{"title": text(node.attrib.get("grandparentTitle") or node.attrib.get("parentTitle") or node.attrib.get("title")),
                 "subtitle": text(node.attrib.get("title") if node.attrib.get("parentTitle") else node.attrib.get("year")),
                 "image_ref": self._thumb(node, "thumb", "parentThumb")} for node in list(root)[:12]]


# ------------------------------------------------------------------ downloads
class Aria2Adapter(Service):
    adapter_id = "aria2"
    KEYS = ["gid", "status", "totalLength", "completedLength", "downloadSpeed", "uploadSpeed", "files", "bittorrent"]

    def call(self, instance: dict[str, Any], method: str, *params: Any) -> Any:
        secret = self.secret(instance, "token", "password")
        base = self.base(instance)
        body = json.dumps({"jsonrpc": "2.0", "id": "qnap", "method": method, "params": [*([f"token:{secret}"] if secret else []), *params]}).encode()
        _, _, raw = request_bytes(base if base.endswith("/jsonrpc") else base + "/jsonrpc", method="POST", data=body, headers={"Content-Type": "application/json"},
                                  accepted_statuses={400}, max_bytes=BIG, **self.options(instance))
        try:
            answer = json.loads(raw)
        except ValueError as exc:
            raise IntegrationError("invalid_upstream_json", "这个地址没有 Aria2 接口。") from exc
        if not isinstance(answer, dict) or "result" not in answer:
            message = text(((answer if isinstance(answer, dict) else {}).get("error") or {}).get("message"))
            if message == "Unauthorized":
                raise IntegrationError("authentication_failed", "Aria2 不接受这个 RPC 密钥。", 401)
            raise IntegrationError("upstream_api_error", "服务的接口返回了错误。")
        return answer["result"]

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        total = self.call(instance, "aria2.getGlobalStat")
        tasks = [*self.call(instance, "aria2.tellActive", self.KEYS), *self.call(instance, "aria2.tellWaiting", 0, 20, self.KEYS)]
        rows = []
        for item in tasks:
            files = item.get("files") or [{}]
            path = text(files[0].get("path"), 400) or text(next((uri.get("uri") for uri in files[0].get("uris") or []), ""), 400)
            name = text(((item.get("bittorrent") or {}).get("info") or {}).get("name")) or urllib.parse.unquote(path.rstrip("/").rpartition("/")[2])
            size, done = number(item.get("totalLength")) or 0, number(item.get("completedLength")) or 0
            down = 0 if item.get("status") == "paused" else number(item.get("downloadSpeed")) or 0  # its speed is an average that lingers
            rows.append({"title": name or text(item.get("gid")), "percent": share(done, size), "down": down, "up": number(item.get("uploadSpeed")) or 0,
                         "eta": round((size - done) / down) if down and size > done else None, "paused": item.get("status") == "paused",
                         "seeding": bool(size) and done >= size, "action": {"ids": [text(item.get("gid"))]}})
        down, up = number(total.get("downloadSpeed")) or 0, number(total.get("uploadSpeed")) or 0
        return {"health": "ok", "download_speed": down, "upload_speed": up, "torrent_count": len(rows),
                "panel": {"kind": "download", "transfers": rows[:8], "empty": "现在没有下载任务",
                          "stats": [stat("down", "下载", down, "B/s"), stat("up", "上传", up, "B/s"), stat("downloading", "下载中", total.get("numActive")),
                                    stat("waiting", "等待", total.get("numWaiting")), stat("done", "已停止", total.get("numStopped"))]}}

    def action(self, instance: dict[str, Any], action: str, payload: dict[str, Any]) -> dict[str, Any]:
        method = {"pause": "aria2.pause", "resume": "aria2.unpause"}.get(action)
        ids = payload.get("ids")
        if not method:
            return super().action(instance, action, payload)
        if not isinstance(ids, list) or not 1 <= len(ids) <= 50 or not all(re.fullmatch(r"[0-9a-f]{6,16}", str(item)) for item in ids):
            raise IntegrationError("invalid_torrent_ids", "任务标识不正确。", 422)
        for item in ids:
            self.call(instance, method, str(item))
        return {"ok": True, "action": action, "affected": len(ids)}


class SabnzbdAdapter(Service):
    adapter_id = "sabnzbd"

    def api(self, instance: dict[str, Any], **query: Any) -> dict[str, Any]:
        key = self.need(self.secret(instance, "api_key", "token"), "需要 SABnzbd 的 API 密钥。")
        base = self.base(instance)
        raw = request_text(base, "/api" if base.endswith("/sabnzbd") else "/sabnzbd/api", max_bytes=BIG, query={"output": "json", "apikey": key, **query}, **self.options(instance))
        try:
            answer = json.loads(raw)
        except ValueError as exc:
            # A wrong key is answered in plain text.
            wrong = "API Key" in raw
            raise IntegrationError("authentication_failed" if wrong else "invalid_upstream_json", "SABnzbd 不接受这个 API 密钥。" if wrong else "服务返回的 JSON 不正确。", 401 if wrong else 502) from exc
        if isinstance(answer, dict) and answer.get("status") is False:
            raise IntegrationError("authentication_failed", "SABnzbd 不接受这个 API 密钥。", 401)
        return answer if isinstance(answer, dict) else {}

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        queue = self.api(instance, mode="queue", limit=20).get("queue") or {}
        done = (self.api(instance, mode="history", limit=5).get("history") or {}).get("slots") or []
        speed = round((number(queue.get("kbpersec")) or 0) * 1024)
        rows = []
        for item in queue.get("slots") or []:
            busy = text(item.get("status")) == "Downloading" and not queue.get("paused")
            rows.append({"title": text(item.get("filename")), "percent": number(item.get("percentage")), "down": speed if busy and not any(row["down"] for row in rows) else 0, "up": 0,
                         "eta": span(item.get("timeleft")), "paused": bool(queue.get("paused")) or text(item.get("status")) == "Paused", "action": {"ids": [text(item.get("nzo_id"))]}})
        return {"health": "ok", "version": queue.get("version"), "download_speed": speed, "queue_count": number(queue.get("noofslots_total") or queue.get("noofslots")) or len(rows),
                "panel": {"kind": "download", "transfers": rows[:8], "empty": "现在没有下载任务", "notes_label": "最近完成", "private": True,
                          "notes": [{"title": text(item.get("name")), "time": when(item.get("completed")), "tone": "ok" if item.get("status") == "Completed" else "bad"}
                                    for item in done if item.get("status") in {"Completed", "Failed"}],
                          "stats": [stat("down", "下载", speed, "B/s"), stat("left", "剩余", (number(queue.get("mbleft")) or 0) * 1048576, "B"),
                                    stat("downloading", "队列", len(rows)), stat("free", "可用空间", (number(queue.get("diskspace1")) or 0) * 1073741824, "B")]}}

    def action(self, instance: dict[str, Any], action: str, payload: dict[str, Any]) -> dict[str, Any]:
        ids = payload.get("ids")
        if action not in {"pause", "resume"}:
            return super().action(instance, action, payload)
        if not isinstance(ids, list) or not 1 <= len(ids) <= 50 or not all(re.fullmatch(r"[A-Za-z0-9_-]{4,64}", str(item)) for item in ids):
            raise IntegrationError("invalid_torrent_ids", "任务标识不正确。", 422)
        for item in ids:
            self.api(instance, mode="queue", name=action, value=str(item))
        return {"ok": True, "action": action, "affected": len(ids)}


class NzbgetAdapter(Service):
    adapter_id = "nzbget"

    def rpc(self, instance: dict[str, Any], method: str, *params: Any) -> Any:
        user, password = self.secret(instance, "username"), self.secret(instance, "password")
        answer = self.ask(instance, "/jsonrpc", method="POST", data={"method": method, "params": list(params), "id": 1},
                          headers={"Authorization": basic_auth(user, password)} if user else None)
        if not isinstance(answer, dict) or answer.get("error"):
            raise IntegrationError("upstream_api_error", "服务的接口返回了错误。")
        return answer.get("result")

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        status, groups = self.rpc(instance, "status") or {}, self.rpc(instance, "listgroups", 0) or []
        speed = 0 if status.get("DownloadPaused") else number(status.get("DownloadRate")) or 0
        rows = []
        for item in groups[:8]:
            size, left = number(item.get("FileSizeMB")) or 0, number(item.get("RemainingSizeMB")) or 0
            busy = item.get("Status") == "DOWNLOADING" and speed
            rows.append({"title": text(item.get("NZBName")), "percent": share(size - left, size), "down": speed if busy else 0, "up": 0,
                         "eta": round(left * 1048576 / speed) if busy else None, "paused": item.get("Status") == "PAUSED" or bool(status.get("DownloadPaused")),
                         "action": {"ids": [item.get("NZBID")]}})
        return {"health": "ok", "download_speed": speed, "queue_count": len(groups),
                "panel": {"kind": "download", "transfers": rows, "empty": "现在没有下载任务",
                          "stats": [stat("down", "下载", speed, "B/s"), stat("left", "剩余", (number(status.get("RemainingSizeMB")) or 0) * 1048576, "B"),
                                    stat("downloading", "队列", len(groups)), stat("free", "可用空间", (number(status.get("FreeDiskSpaceMB")) or 0) * 1048576, "B")]}}

    def action(self, instance: dict[str, Any], action: str, payload: dict[str, Any]) -> dict[str, Any]:
        command = {"pause": "GroupPause", "resume": "GroupResume"}.get(action)
        ids = payload.get("ids")
        if not command:
            return super().action(instance, action, payload)
        if not isinstance(ids, list) or not 1 <= len(ids) <= 50 or not all(isinstance(item, int) and not isinstance(item, bool) and item > 0 for item in ids):
            raise IntegrationError("invalid_torrent_ids", "任务标识不正确。", 422)
        self.rpc(instance, "editqueue", command, "", ids)
        return {"ok": True, "action": action, "affected": len(ids)}


class MetubeAdapter(Service):
    """MeTube has no accounts: what its own page shows is open to the home network."""
    adapter_id = "metube"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        found = self.ask(instance, "/history")
        if not isinstance(found, dict) or not isinstance(found.get("queue"), list):
            raise IntegrationError("invalid_upstream_json", "这个地址不是 MeTube。")
        queue, done = [item for item in found["queue"] if isinstance(item, dict)], [item for item in found.get("done") or [] if isinstance(item, dict)]
        pending = found.get("pending") or []
        rows = [{"title": text(item.get("title")), "percent": round(number(item.get("percent")), 1) if number(item.get("percent")) is not None else None,
                 "down": number(item.get("speed")) or 0, "up": 0, "eta": number(item.get("eta"))} for item in queue]
        recent = sorted(done, key=lambda item: -(number(item.get("timestamp")) or 0))[:5]
        failed = [item for item in done if item.get("status") == "error"]
        return {"health": "ok", "download_speed": sum(row["down"] for row in rows), "queue_count": len(rows),
                "panel": {"kind": "download", "transfers": rows[:8], "empty": "现在没有下载任务", "notes_label": "最近下载", "private": True,
                          "notes": [{"title": text(item.get("title")), "time": self._time(item.get("timestamp")), "tone": "bad" if item.get("status") == "error" else "ok"} for item in recent],
                          "stats": [stat("down", "下载", sum(row["down"] for row in rows), "B/s"), stat("downloading", "下载中", len(rows)), stat("waiting", "等待", len(pending)),
                                    stat("done", "已完成", len(done) - len(failed)), stat("failed", "失败", len(failed))]}}

    @staticmethod
    def _time(value: Any) -> float | None:
        found = number(value)
        while found and found > 10_000_000_000:  # nanoseconds
            found /= 1000
        return found


class YtDlpWebuiAdapter(Service):
    adapter_id = "ytdlp_webui"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        user, password = self.secret(instance, "username"), self.secret(instance, "password")
        if user and password:
            found = self.signed_in(instance, lambda: self.ask(instance, "/auth/login", method="POST", data={"username": user, "password": password}),
                                   lambda token: self.ask(instance, "/api/v1/running", headers={"X-Authentication": str(token)}))
        else:
            found = self.ask(instance, "/api/v1/running")
        if not isinstance(found, list) and found is not None:
            raise IntegrationError("invalid_upstream_json", "这个地址不是 yt-dlp WebUI。")
        rows, notes = [], []
        for item in found or []:
            about, progress = item.get("info") or {}, item.get("progress") or {}
            title = text(about.get("title") or about.get("url"))
            state = number(progress.get("process_status"))
            if state in (0, 1):
                rows.append({"title": title, "percent": number(text(progress.get("percentage"))), "down": number(progress.get("speed")) or 0, "up": 0, "eta": number(progress.get("eta")) or None})
            else:
                notes.append({"title": title, "time": when(about.get("created_at")), "tone": "bad" if state == 3 else "ok"})
        notes.sort(key=lambda item: -(item["time"] or 0))
        return {"health": "ok", "download_speed": sum(row["down"] for row in rows), "queue_count": len(rows),
                "panel": {"kind": "download", "transfers": rows[:8], "empty": "现在没有下载任务", "notes": notes[:5], "notes_label": "最近下载", "private": True,
                          "stats": [stat("down", "下载", sum(row["down"] for row in rows), "B/s"), stat("downloading", "下载中", len(rows)), stat("done", "已完成", len(notes))]}}


# ------------------------------------------------------------------ files and photos
class ImmichAdapter(Service):
    adapter_id = "immich"

    def headers(self, instance: dict[str, Any]) -> dict[str, str]:
        return {"x-api-key": self.need(self.secret(instance, "api_key", "token"), "需要 Immich 的 API 密钥。")}

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        version = self.ask(instance, "/api/server/version")
        disk = self.maybe(instance, "/api/server/storage") or {}
        # Server-wide figures need an administrator's key; any key can count its own photos.
        whole = self.keep(instance, "statistics", 300, lambda: self.maybe(instance, "/api/server/statistics"))
        own = None if whole else self.ask(instance, "/api/assets/statistics")
        figures = whole or {"photos": own.get("images"), "videos": own.get("videos")}
        rows = [{"title": text(item.get("userName")), "value": number(item.get("usage")), "unit": "B", "percent": share(item.get("usage"), figures.get("usage"))}
                for item in sorted(figures.get("usageByUser") or [], key=lambda item: -(number(item.get("usage")) or 0))]
        used, total = number(disk.get("diskUseRaw")), number(disk.get("diskSizeRaw"))
        return {"health": "ok", "version": ".".join(str(version.get(key, 0)) for key in ("major", "minor", "patch")), "photo_count": number(figures.get("photos")), "video_count": number(figures.get("videos")),
                "panel": {"kind": "service", "rows": rows[:8], "rows_label": "每个人占用", "private": True, "storage": {"label": "所在的卷", "used": used, "total": total} if used is not None and total else None,
                          "stats": [stat("photos", "照片", figures.get("photos")), stat("videos", "视频", figures.get("videos")), stat("size", "占用", figures.get("usage"), "B"),
                                    *([stat("users", "用户", len(rows))] if rows else [])]}}


class OpenListAdapter(Service):
    """OpenList and AList v3."""
    adapter_id = "openlist"

    def _login(self, instance: dict[str, Any]) -> str:
        answer = self.ask(instance, "/api/auth/login", method="POST", data={"username": self.secret(instance, "username"), "password": self.secret(instance, "password")})
        token = (answer.get("data") or {}).get("token") if isinstance(answer, dict) and answer.get("code") == 200 else None
        if not token:
            raise IntegrationError("authentication_failed", "OpenList 拒绝了这组用户名和密码。", 401)
        return str(token)

    def _admin(self, instance: dict[str, Any], token: str, path: str, query: dict[str, Any] | None = None) -> Any:
        answer = self.ask(instance, path, headers={"Authorization": token}, query=query)
        if not isinstance(answer, dict) or answer.get("code") != 200:
            raise IntegrationError("authentication_failed", "OpenList 不接受这个令牌（需要管理员令牌）。", 401)
        return answer.get("data")

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        public = self.ask(instance, "/api/public/settings")
        about = public.get("data") if isinstance(public, dict) and isinstance(public.get("data"), dict) else {}
        result: dict[str, Any] = {"health": "ok", "version": about.get("version"), "site_title": about.get("site_title")}
        token = self.secret(instance, "token", "api_key")
        if not token and not (self.secret(instance, "username") and self.secret(instance, "password")):
            return result

        def read(key: str) -> tuple[list[dict[str, Any]], dict[str, int]]:
            content = (self._admin(instance, key, "/api/admin/storage/list", {"page": 1, "per_page": 500}) or {}).get("content") or []
            waiting = {}
            for name in ("upload", "copy", "offline_download"):
                try:
                    waiting[name] = len(self._admin(instance, key, f"/api/admin/task/{name}/undone") or [])
                except IntegrationError:
                    continue
            return [item for item in content if isinstance(item, dict)], waiting

        storages, waiting = read(token) if token else self.signed_in(instance, lambda: self._login(instance), read)
        rows, broken, off = [], 0, 0
        for item in storages:
            state = text(item.get("status"))
            space = item.get("mount_details") if isinstance(item.get("mount_details"), dict) else {}
            disabled, bad = bool(item.get("disabled")), not item.get("disabled") and state.lower() != "work"
            broken, off = broken + bad, off + disabled
            rows.append({"title": text(item.get("mount_path")), "subtitle": text(item.get("driver"), 40), "value": "已停用" if disabled else "异常" if bad else "正常",
                         "tone": "muted" if disabled else "bad" if bad else "ok", "percent": share(space.get("used_space"), space.get("total_space")), "order": 0 if bad else 2 if disabled else 1})
        rows.sort(key=lambda row: row["order"])
        return {**result, "storage_count": len(storages), "storage_error_count": broken, "storage_disabled_count": off,
                "panel": {"kind": "service", "rows": rows[:10], "rows_label": "存储", "empty": "还没有添加存储",
                          "stats": [stat("storages", "存储", len(storages)), stat("problems", "异常", broken), stat("tasks", "进行中的任务", sum(waiting.values())) if waiting else stat("off", "已停用", off)]}}


class SyncthingAdapter(Service):
    adapter_id = "syncthing"
    STATES = {"idle": ("已同步", "ok"), "syncing": ("同步中", "busy"), "scanning": ("扫描中", "busy"), "sync-preparing": ("同步中", "busy"), "error": ("出错", "bad"), "": ("未知", "muted")}

    def headers(self, instance: dict[str, Any]) -> dict[str, str]:
        return {"X-API-Key": self.need(self.secret(instance, "api_key", "token"), "需要 Syncthing 的 API 密钥。")}

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        version = self.ask(instance, "/rest/system/version")
        status = self.ask(instance, "/rest/system/status")
        folders = [item for item in self.ask(instance, "/rest/config/folders") or [] if isinstance(item, dict)]
        links = {key: item for key, item in (self.ask(instance, "/rest/system/connections").get("connections") or {}).items() if key != status.get("myID")}
        rows, need, size = [], 0, 0
        for folder in folders[:20]:
            state = {} if folder.get("paused") else self.maybe(instance, "/rest/db/status", query={"folder": folder.get("id")}) or {}
            whole, missing = number(state.get("globalBytes")) or 0, number(state.get("needBytes")) or 0
            need, size = need + missing, size + whole
            label, tone = ("已暂停", "muted") if folder.get("paused") else self.STATES.get(text(state.get("state")), ("同步中", "busy"))
            if tone == "ok" and (missing or number(state.get("errors"))):
                label, tone = ("有错误", "bad") if number(state.get("errors")) else ("未同步完", "warn")
            rows.append({"title": text(folder.get("label") or folder.get("id")), "value": label, "tone": tone, "percent": share(whole - missing, whole) if whole else None})
        online = sum(1 for item in links.values() if isinstance(item, dict) and item.get("connected"))
        return {"health": "ok", "version": version.get("version"), "device_count": len(links), "connected_device_count": online,
                "panel": {"kind": "service", "rows": rows[:10], "rows_label": "文件夹", "empty": "还没有同步文件夹", "private": True,
                          "stats": [stat("online", "在线设备", online), stat("devices", "全部设备", len(links)), stat("size", "总大小", size, "B"), stat("left", "待同步", need, "B")]}}


class NextcloudAdapter(Service):
    adapter_id = "nextcloud"

    def headers(self, instance: dict[str, Any]) -> dict[str, str]:
        base = {"OCS-APIRequest": "true", "Accept": "application/json"}
        token = self.secret(instance, "token")
        if token:
            return {**base, "NC-Token": token}
        user, password = self.secret(instance, "username"), self.secret(instance, "password")
        if not user or not password:
            raise IntegrationError("credentials_required", "需要服务器信息令牌，或者管理员用户名和应用密码。", 422)
        return {**base, "Authorization": basic_auth(user, password)}

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        answer = self.ask(instance, "/ocs/v2.php/apps/serverinfo/api/v1/info", query={"format": "json", "skipApps": "false"})
        data = ((answer.get("ocs") or {}).get("data") or {}) if isinstance(answer, dict) else {}
        cloud, active = data.get("nextcloud") or {}, data.get("activeUsers") or {}
        system, storage, shares = cloud.get("system") or {}, cloud.get("storage") or {}, cloud.get("shares") or {}
        updates = number((system.get("apps") or {}).get("num_updates_available"))
        rows = [{"title": "有应用可以更新", "value": updates, "tone": "warn"}] if updates else []
        return {"health": "ok", "version": system.get("version"), "file_count": number(storage.get("num_files")), "user_count": number(storage.get("num_users")),
                "panel": {"kind": "service", "rows": rows, "rows_label": "需要处理",
                          "stats": [stat("files", "文件", storage.get("num_files")), stat("users", "用户", storage.get("num_users")), stat("active", "1 小时内活跃", active.get("last1hour")),
                                    stat("shares", "分享", shares.get("num_shares")), stat("free", "可用空间", system.get("freespace"), "B")]}}


class PaperlessAdapter(Service):
    adapter_id = "paperless"

    def headers(self, instance: dict[str, Any]) -> dict[str, str]:
        return {"Authorization": "Token " + self.need(self.secret(instance, "token", "api_key"), "需要 Paperless-ngx 的 API 令牌。", "token_required"), "Accept": "application/json"}

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        found = self.ask(instance, "/api/statistics/")
        kinds = sorted((item for item in found.get("document_file_type_counts") or [] if isinstance(item, dict)), key=lambda item: -(number(item.get("mime_type_count")) or 0))
        total = number(found.get("documents_total"))
        rows = [{"title": text(item.get("mime_type")).rpartition("/")[2].upper()[:24], "value": number(item.get("mime_type_count")), "percent": share(item.get("mime_type_count"), total)} for item in kinds[:5]]
        return {"health": "ok", "document_count": total, "inbox_count": number(found.get("documents_inbox")),
                "panel": {"kind": "service", "rows": rows, "rows_label": "文件类型", "empty": "还没有文档",
                          "stats": [stat("documents", "文档", total), stat("inbox", "收件箱", found.get("documents_inbox")), stat("tags", "标签", found.get("tag_count")),
                                    stat("people", "通信方", found.get("correspondent_count"))]}}


# ------------------------------------------------------------------ home
class HomeAssistantAdapter(Service):
    adapter_id = "home_assistant"
    SHOWN = ("temperature", "humidity", "pm25", "carbon_dioxide", "power", "energy")

    def headers(self, instance: dict[str, Any]) -> dict[str, str]:
        return {"Authorization": "Bearer " + self.need(self.secret(instance, "token", "api_key"), "需要 Home Assistant 的长期访问令牌。", "token_required")}

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        states = [item for item in self.ask(instance, "/api/states") or [] if isinstance(item, dict)]
        config = self.keep(instance, "config", 3600, lambda: self.maybe(instance, "/api/config") or {})
        by_id = {text(item.get("entity_id")): item for item in states}

        def kind(item: dict[str, Any]) -> str:
            return text((item.get("attributes") or {}).get("device_class"))

        def count(domain: str, state: str, classes: tuple[str, ...] = ()) -> int:
            return sum(1 for key, item in by_id.items() if key.startswith(domain + ".") and item.get("state") == state and (not classes or kind(item) in classes))

        chosen = [part for part in re.split(r"[\s,，;；]+", text(self.setting(instance, "entities"), 2000)) if part]
        usable = [item for key, item in by_id.items() if key.startswith("sensor.") and kind(item) in self.SHOWN and number(item.get("state")) is not None]
        shown = [by_id[key] for key in chosen if key in by_id] if chosen else sorted(usable, key=lambda item: self.SHOWN.index(kind(item)))[:8]
        rows = [self._row(item) for item in shown[:16]]
        lights = sum(1 for key in by_id if key.startswith("light."))
        return {"health": "ok", "version": config.get("version"), "entity_count": len(states), "lights_on": count("light", "on"),
                "panel": {"kind": "service", "rows": rows, "rows_label": "传感器", "private": True,
                          "stats": [stat("home", "在家", count("person", "home")), *([stat("lights", "开着的灯", count("light", "on"))] if lights else []),
                                    stat("switches", "开着的开关", count("switch", "on")), stat("open", "没关的门窗", count("binary_sensor", "on", ("door", "window", "opening", "garage_door"))),
                                    stat("updates", "可更新", count("update", "on"))]}}

    STATES = {"on": "开", "off": "关", "home": "在家", "not_home": "外出", "unavailable": "不可用", "unknown": "未知", "open": "打开", "closed": "关闭", "locked": "已上锁", "unlocked": "未上锁"}

    def _row(self, item: dict[str, Any]) -> dict[str, Any]:
        about, state = item.get("attributes") or {}, text(item.get("state"), 60)
        value = number(state)
        return {"title": text(about.get("friendly_name") or item.get("entity_id")), "value": value if value is not None else self.STATES.get(state, state),
                "suffix": text(about.get("unit_of_measurement"), 12), "raw_suffix": True, "tone": "muted" if state in {"unavailable", "unknown"} else ""}


class FrigateAdapter(Service):
    adapter_id = "frigate"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        stats = self.ask(instance, "/api/stats")
        if not isinstance(stats, dict) or not isinstance(stats.get("cameras", {}), dict):
            raise IntegrationError("invalid_upstream_json", "这个地址不是 Frigate。")
        service = stats.get("service") or {}
        # Before 0.13 the cameras stood next to the other figures.
        cameras = stats.get("cameras") or {key: item for key, item in stats.items() if isinstance(item, dict) and "camera_fps" in item}
        events = self.maybe(instance, "/api/events", list, query={"limit": 5, "include_thumbnails": 0}) or []
        rows = [{"title": text(name).replace("_", " "), "value": number(item.get("camera_fps")), "suffix": "帧/秒", "tone": "ok" if number(item.get("camera_fps")) else "bad"}
                for name, item in cameras.items() if isinstance(item, dict)]
        speeds = [number(item.get("inference_speed")) for item in (stats.get("detectors") or {}).values() if isinstance(item, dict)]
        speeds = [value for value in speeds if value is not None]
        space = (service.get("storage") or {}).get("/media/frigate/recordings") or {}
        used, total = number(space.get("used")), number(space.get("total"))
        return {"health": "ok", "version": service.get("version"), "camera_count": len(rows), "camera_offline_count": sum(1 for row in rows if row["tone"] == "bad"),
                "panel": {"kind": "service", "rows": rows[:10], "rows_label": "摄像头", "empty": "还没有摄像头", "private": True, "notes_label": "最近的事件",
                          "notes": [{"title": text(item.get("label")), "subtitle": text(item.get("camera")).replace("_", " "), "time": when(item.get("start_time")), "tone": "ok"} for item in events if isinstance(item, dict)],
                          "storage": {"label": "录像空间", "used": used * 1048576, "total": total * 1048576} if used is not None and total else None,
                          "stats": [stat("cameras", "摄像头", len(rows)), stat("offline", "没有画面", sum(1 for row in rows if row["tone"] == "bad")),
                                    stat("detections", "每秒识别", stats.get("detection_fps")), *([stat("inference", "识别用时", round(sum(speeds) / len(speeds), 1), "ms")] if speeds else [])]}}


# ------------------------------------------------------------------ network
class AdGuardAdapter(Service):
    adapter_id = "adguard"

    def headers(self, instance: dict[str, Any]) -> dict[str, str]:
        user = self.secret(instance, "username")
        return {"Authorization": basic_auth(user, self.secret(instance, "password"))} if user else {}

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        status, found = self.ask(instance, "/control/status"), self.ask(instance, "/control/stats")
        asked, stopped = number(found.get("num_dns_queries")) or 0, number(found.get("num_blocked_filtering")) or 0
        top = [(key, number(value)) for item in found.get("top_blocked_domains") or [] if isinstance(item, dict) for key, value in item.items()]
        on = status.get("protection_enabled") is not False
        return {"health": "ok", "version": status.get("version"), "query_count": asked, "blocked_count": stopped, "protection_enabled": on,
                "panel": {"kind": "service", "rows": [{"title": text(key, 80), "value": value, "suffix": "次", "percent": share(value, top[0][1])} for key, value in top[:5]], "rows_label": "拦截最多", "private": True,
                          "alert": "" if on else "保护已关闭",
                          "spark": {"label": "查询和拦截", "values": self._series(found.get("dns_queries")), "second": self._series(found.get("blocked_filtering"))},
                          "stats": [stat("queries", "查询", asked), stat("blocked", "已拦截", stopped), stat("ratio", "拦截率", share(stopped, asked) or 0, "%"),
                                    stat("speed", "平均用时", round((number(found.get("avg_processing_time")) or 0) * 1000, 1), "ms")]}}

    @staticmethod
    def _series(value: Any) -> list[Any]:
        return [number(item) or 0 for item in value][-48:] if isinstance(value, list) else []


class PiholeAdapter(Service):
    """Pi-hole 6 with an (app) password; Pi-hole 5 with its API token."""
    adapter_id = "pihole"

    def _login(self, instance: dict[str, Any]) -> str:
        answer = self.ask(instance, "/api/auth", method="POST", data={"password": self.secret(instance, "password", "token")})
        session = answer.get("session") if isinstance(answer, dict) and isinstance(answer.get("session"), dict) else {}
        if not session.get("valid"):
            raise IntegrationError("authentication_failed", "Pi-hole 不接受这个密码。", 401)
        return str(session.get("sid") or "")

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        def read(sid: str) -> tuple[Any, Any, Any, Any]:
            headers = {"X-FTL-SID": sid} if sid else {}
            summary = self.ask(instance, "/api/stats/summary", headers=headers)
            return (summary, self.maybe(instance, "/api/history", headers=headers), self.maybe(instance, "/api/stats/top_domains", headers=headers, query={"blocked": "true", "count": 5}),
                    self.maybe(instance, "/api/dns/blocking", headers=headers))

        try:
            summary, history, top, blocking = self.signed_in(instance, lambda: self._login(instance), read, seconds=1500)
        except IntegrationError as exc:
            if getattr(exc, "upstream_status", None) != 404:
                raise
            return self._version5(instance)
        queries, clients, gravity = summary.get("queries") or {}, summary.get("clients") or {}, summary.get("gravity") or {}
        points = [item for item in (history or {}).get("history") or [] if isinstance(item, dict)][-144:]
        merged = [points[index:index + 3] for index in range(0, len(points), 3)]
        return self._answer(queries.get("total"), queries.get("blocked"), queries.get("percent_blocked"), clients.get("active"), gravity.get("domains_being_blocked"),
                            [(item.get("domain"), number(item.get("count"))) for item in (top or {}).get("domains") or [] if isinstance(item, dict)],
                            [sum(number(item.get("total")) or 0 for item in group) for group in merged], [sum(number(item.get("blocked")) or 0 for item in group) for group in merged],
                            (blocking or {}).get("blocking") != "disabled")

    def _version5(self, instance: dict[str, Any]) -> dict[str, Any]:
        found = self.ask(instance, "/admin/api.php", query={"summaryRaw": "", "topItems": 5, "auth": self.secret(instance, "password", "token")})
        if not isinstance(found, dict) or "dns_queries_today" not in found:
            raise IntegrationError("authentication_failed", "Pi-hole 不接受这个 API 令牌。", 401)
        ads = found.get("top_ads") if isinstance(found.get("top_ads"), dict) else {}
        return self._answer(found.get("dns_queries_today"), found.get("ads_blocked_today"), found.get("ads_percentage_today"), found.get("unique_clients"), found.get("domains_being_blocked"),
                            [(key, number(value)) for key, value in ads.items()], [], [], found.get("status") != "disabled")

    @staticmethod
    def _answer(asked: Any, stopped: Any, ratio: Any, clients: Any, lists: Any, top: list[tuple[Any, Any]], series: list[Any], second: list[Any], on: bool) -> dict[str, Any]:
        return {"health": "ok", "query_count": number(asked), "blocked_count": number(stopped), "protection_enabled": on,
                "panel": {"kind": "service", "rows": [{"title": text(key, 80), "value": value, "suffix": "次", "percent": share(value, top[0][1])} for key, value in top[:5]], "rows_label": "拦截最多", "private": True,
                          "alert": "" if on else "保护已关闭", "spark": {"label": "查询和拦截", "values": series, "second": second},
                          "stats": [stat("queries", "查询", asked), stat("blocked", "已拦截", stopped), stat("ratio", "拦截率", round(number(ratio) or 0, 1), "%"), stat("clients", "设备", clients),
                                    stat("lists", "拦截名单", lists)]}}


class NginxProxyManagerAdapter(Service):
    adapter_id = "npm"

    def _login(self, instance: dict[str, Any]) -> str:
        user, password = self.secret(instance, "username"), self.secret(instance, "password")
        if not user or not password:
            raise IntegrationError("credentials_required", "需要登录邮箱和密码。", 422)
        try:
            answer = self.ask(instance, "/api/tokens", method="POST", data={"identity": user, "secret": password})
        except IntegrationError as exc:
            if exc.upstream_status != 400:  # a wrong password is a "bad request" here
                raise
            raise IntegrationError("authentication_failed", "Nginx Proxy Manager 不接受这组邮箱和密码。", 401) from exc
        token = answer.get("token") if isinstance(answer, dict) else None
        if not token:
            raise IntegrationError("authentication_failed", "这个账号开启了两步验证，或者密码不对。", 401)
        return str(token)

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        def read(token: str) -> tuple[Any, Any, Any]:
            headers = {"Authorization": "Bearer " + token}
            return (self.ask(instance, "/api/nginx/proxy-hosts", headers=headers), self.maybe(instance, "/api/nginx/certificates", list, headers=headers), self.maybe(instance, "/api/reports/hosts", headers=headers))

        hosts, certificates, report = self.signed_in(instance, lambda: self._login(instance), read, seconds=43200)
        hosts, certificates = [item for item in hosts or [] if isinstance(item, dict)], [item for item in certificates or [] if isinstance(item, dict)]
        bad = [item for item in hosts if item.get("enabled") and (item.get("meta") or {}).get("nginx_online") is False]
        rows = [{"title": text((item.get("domain_names") or [""])[0], 80), "value": "配置出错", "tone": "bad"} for item in bad]
        dated = sorted(((when(item.get("expires_on")), item) for item in certificates if when(item.get("expires_on"))), key=lambda pair: pair[0])
        for moment, item in dated:
            days = int((moment - time.time()) // 86400)
            rows.append({"title": text(item.get("nice_name") or (item.get("domain_names") or [""])[0], 80), "subtitle": "证书", "value": days, "suffix": "天后到期", "tone": "bad" if days < 7 else "warn" if days < 21 else "ok"})
        return {"health": "ok", "host_count": len(hosts), "certificate_count": len(certificates), "problem_count": len(bad),
                "panel": {"kind": "service", "rows": rows[:8], "rows_label": "证书和异常", "empty": "还没有代理", "private": True,
                          "stats": [stat("hosts", "代理", sum(1 for item in hosts if item.get("enabled"))), stat("off", "已停用", sum(1 for item in hosts if not item.get("enabled"))),
                                    stat("streams", "端口转发", (report or {}).get("stream")), stat("certificates", "证书", len(certificates)), stat("problems", "异常", len(bad))]}}


class TraefikAdapter(Service):
    adapter_id = "traefik"

    def headers(self, instance: dict[str, Any]) -> dict[str, str]:
        user = self.secret(instance, "username")
        return {"Authorization": basic_auth(user, self.secret(instance, "password"))} if user else {}

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        found = self.ask(instance, "/api/overview")
        if not isinstance(found, dict) or not isinstance(found.get("http"), dict):
            raise IntegrationError("invalid_upstream_json", "这个地址不是 Traefik 的控制台。")
        version = self.maybe(instance, "/api/version") or {}
        parts = [found["http"].get(key) or {} for key in ("routers", "services", "middlewares")]
        errors, warnings = sum(number(item.get("errors")) or 0 for item in parts), sum(number(item.get("warnings")) or 0 for item in parts)
        broken = [item for item in (self.maybe(instance, "/api/http/routers", list, query={"status": "disabled"}) or []) if isinstance(item, dict)] if errors else []
        return {"health": "ok", "version": version.get("Version"), "router_count": number(parts[0].get("total")), "problem_count": errors,
                "panel": {"kind": "service", "rows": [{"title": text(item.get("name")), "subtitle": text(item.get("rule"), 80), "value": "出错", "tone": "bad"} for item in broken[:6]], "rows_label": "需要处理",
                          "stats": [stat("routers", "路由", parts[0].get("total")), stat("services", "服务", parts[1].get("total")), stat("middlewares", "中间件", parts[2].get("total")),
                                    stat("warnings", "警告", warnings), stat("problems", "错误", errors)]}}


class LuckyAdapter(Service):
    adapter_id = "lucky"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        from app.services.address_policy import LuckyClient, LuckyClientError
        from app.storage.address_policy_db import AddressPolicyError
        token = self.need(self.secret(instance, "token", "api_key"), "需要 Lucky 的 OpenToken。", "token_required")
        try:
            rules = LuckyClient(self.base(instance), token).fetch_rules()
        except AddressPolicyError as exc:
            raise IntegrationError(exc.code, exc.message, 422) from exc
        except LuckyClientError as exc:
            code = str(exc)
            if code in {"lucky_auth_failed", "lucky_token_invalid"}:
                raise IntegrationError("authentication_failed", "Lucky 不接受这个 OpenToken。", 401) from exc
            if code == "lucky_timeout":
                raise IntegrationError("upstream_timeout", "等了很久没有回应。") from exc
            if code == "lucky_unreachable":
                raise IntegrationError("upstream_unreachable", "连不上设置的服务。") from exc
            raise IntegrationError("upstream_api_error", "Lucky 返回了错误。") from exc
        on = [item for item in rules if item["enabled"]]
        rows = [{"title": item["domain"], "subtitle": item["rule_name"], "value": "启用" if item["enabled"] else "已停用", "tone": "ok" if item["enabled"] else "muted"}
                for item in sorted(rules, key=lambda item: not item["enabled"])]
        return {"health": "ok", "rule_count": len({item["rule_key"] for item in rules}), "domain_count": len(on),
                "panel": {"kind": "service", "rows": rows[:10], "rows_label": "反向代理", "empty": "还没有反向代理", "private": True,
                          "stats": [stat("rules", "规则", len({item["rule_key"] for item in rules})), stat("domains", "启用的域名", len(on)), stat("off", "已停用", len(rules) - len(on))]}}


# ------------------------------------------------------------------ operations and development
class PortainerAdapter(Service):
    adapter_id = "portainer"

    def headers(self, instance: dict[str, Any]) -> dict[str, str]:
        return {"X-API-Key": self.need(self.secret(instance, "api_key", "token"), "需要 Portainer 的访问令牌。")}

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        status = self.maybe(instance, "/api/system/status") or self.maybe(instance, "/api/status") or {}
        found = [item for item in self.ask(instance, "/api/endpoints") or [] if isinstance(item, dict)]
        rows, running, stopped = [], 0, 0
        for item in found:
            last = next((shot for shot in item.get("Snapshots") or [] if isinstance(shot, dict)), {})
            up, down = number(last.get("RunningContainerCount")) or 0, number(last.get("StoppedContainerCount")) or 0
            running, stopped = running + up, stopped + down
            online = item.get("Status") == 1
            rows.append({"title": text(item.get("Name")), "value": up if online else "离线", "suffix": "个在运行" if online else "", "tone": "ok" if online else "bad"})
        return {"health": "ok", "version": status.get("Version"), "endpoint_count": len(found),
                "panel": {"kind": "service", "rows": rows[:8], "rows_label": "环境", "empty": "还没有环境", "private": True,
                          "stats": [stat("endpoints", "环境", len(found)), stat("running", "运行中", running), stat("stopped", "已停止", stopped)]}}


class UptimeKumaAdapter(Service):
    """Uptime Kuma's own /metrics, which takes an API key as the password."""
    adapter_id = "uptime_kuma"
    LINE = re.compile(r'^(monitor_status|monitor_response_time)\{(.*)\}\s+([0-9.eE+-]+|NaN)')
    STATES = {0: ("离线", "bad"), 1: ("正常", "ok"), 2: ("重试中", "warn"), 3: ("维护中", "muted")}

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        key = self.need(self.secret(instance, "api_key", "token"), "需要 Uptime Kuma 的 API 密钥。")
        raw = request_text(self.base(instance), "/metrics", headers={"Authorization": basic_auth("", key)}, max_bytes=BIG, **self.options(instance))
        monitors: dict[str, dict[str, Any]] = {}
        for line in raw.splitlines():
            match = self.LINE.match(line)
            if not match:
                continue
            labels = {name: value.replace('\\"', '"').replace("\\\\", "\\") for name, value in re.findall(r'(\w+)="((?:[^"\\]|\\.)*)"', match.group(2))}
            monitor = monitors.setdefault(labels.get("monitor_id") or labels.get("monitor_name", ""), {"title": labels.get("monitor_name", ""), "group": labels.get("monitor_type") == "group"})
            monitor["status" if match.group(1) == "monitor_status" else "speed"] = number(match.group(3))
        rows = []
        for item in monitors.values():
            if item["group"] or item.get("status") is None:
                continue
            label, tone = self.STATES.get(int(item["status"]), ("未知", "muted"))
            quick = tone == "ok" and (item.get("speed") or 0) > 0
            rows.append({"title": text(item["title"]), "value": round(item["speed"]) if quick else label, "suffix": "ms" if quick else "", "raw_suffix": True, "tone": tone})
        rows.sort(key=lambda row: ("bad", "warn", "muted", "ok").index(row["tone"]))
        down = sum(1 for row in rows if row["tone"] == "bad")
        speeds = [row["value"] for row in rows if row["suffix"]]
        return {"health": "ok", "monitor_count": len(rows), "down_count": down,
                "panel": {"kind": "service", "rows": rows[:12], "rows_label": "监控项", "empty": "还没有监控项", "private": True,
                          "stats": [stat("up", "正常", sum(1 for row in rows if row["tone"] == "ok")), stat("down_count", "离线", down), stat("total", "全部", len(rows)),
                                    *([stat("speed", "平均响应", round(sum(speeds) / len(speeds)), "ms")] if speeds else [])]}}


class ScrutinyAdapter(Service):
    adapter_id = "scrutiny"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        found = self.ask(instance, "/api/summary")
        disks = ((found.get("data") or {}).get("summary") if isinstance(found, dict) else None)
        if not isinstance(disks, dict):
            raise IntegrationError("invalid_upstream_json", "这个地址不是 Scrutiny。")
        rows, bad, heat = [], 0, []
        for item in disks.values():
            device, smart = item.get("device") or {}, item.get("smart") or {}
            if device.get("archived"):
                continue
            failed, warm = bool(number(device.get("device_status"))), number(smart.get("temp"))
            bad += failed
            if warm:
                heat.append(warm)
            rows.append({"title": text(device.get("label") or device.get("model_name") or device.get("device_name")), "subtitle": text(device.get("device_name"), 40),
                         "value": "有问题" if failed else warm if warm else "正常", "suffix": "" if failed or not warm else "°C", "raw_suffix": True, "tone": "bad" if failed else "ok"})
        rows.sort(key=lambda row: row["tone"] != "bad")
        return {"health": "ok", "disk_count": len(rows), "problem_count": bad,
                "panel": {"kind": "service", "rows": rows[:12], "rows_label": "硬盘", "empty": "还没有硬盘数据",
                          "stats": [stat("disks", "硬盘", len(rows)), stat("problems", "有问题", bad), *([stat("heat", "最高温度", max(heat), "°C")] if heat else [])]}}


class GiteaAdapter(Service):
    """Gitea and Forgejo."""
    adapter_id = "gitea"

    def headers(self, instance: dict[str, Any]) -> dict[str, str]:
        return {"Authorization": "token " + self.need(self.secret(instance, "token", "api_key"), "需要 Gitea 的访问令牌。", "token_required"), "Accept": "application/json"}

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        version = self.maybe(instance, "/api/v1/version") or {}
        url = join_url(self.base(instance), "/api/v1/repos/search") + "?limit=5&sort=updated&order=desc"
        _, headers, raw = request_bytes(url, headers=self.headers(instance), max_bytes=BIG, **self.options(instance))
        total = number({key.lower(): value for key, value in headers.items()}.get("x-total-count"))
        try:
            repos = [item for item in json.loads(raw).get("data") or [] if isinstance(item, dict)]
        except (ValueError, AttributeError) as exc:
            raise IntegrationError("invalid_upstream_json", "这个地址不是 Gitea。") from exc
        unread = self.maybe(instance, "/api/v1/notifications/new") or {}
        issues = sum(number(item.get("open_issues_count")) or 0 for item in repos)
        return {"health": "ok", "version": version.get("version"), "repository_count": total if total is not None else len(repos),
                "panel": {"kind": "service", "notes": [{"title": text(item.get("full_name")), "time": when(item.get("updated_at")), "tone": "ok"} for item in repos], "notes_label": "最近更新的仓库", "empty": "还没有仓库", "private": True,
                          "stats": [stat("repositories", "仓库", total if total is not None else len(repos)), stat("unread", "未读通知", unread.get("new")), stat("issues", "近期仓库的问题", issues)]}}


class N8nAdapter(Service):
    adapter_id = "n8n"

    def headers(self, instance: dict[str, Any]) -> dict[str, str]:
        return {"X-N8N-API-KEY": self.need(self.secret(instance, "api_key", "token"), "需要 n8n 的 API 密钥。")}

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        flows = [item for item in self.ask(instance, "/api/v1/workflows", query={"limit": 250}).get("data") or [] if isinstance(item, dict)]
        runs = [item for item in (self.maybe(instance, "/api/v1/executions", query={"limit": 50}) or {}).get("data") or [] if isinstance(item, dict)]
        names = {str(item.get("id")): text(item.get("name")) for item in flows}

        def failed(item: dict[str, Any]) -> bool:
            return item.get("status") in {"error", "crashed"} or (item.get("status") is None and item.get("finished") is False)

        return {"health": "ok", "workflow_count": len(flows), "active_count": sum(1 for item in flows if item.get("active")), "failed_count": sum(map(failed, runs)),
                "panel": {"kind": "service", "notes": [{"title": names.get(str(item.get("workflowId")), text(item.get("workflowId"))), "time": when(item.get("stoppedAt") or item.get("startedAt")), "tone": "bad" if failed(item) else "ok"} for item in runs[:6]],
                          "notes_label": "最近运行", "empty": "还没有运行记录", "private": True,
                          "stats": [stat("workflows", "工作流", len(flows)), stat("active", "启用", sum(1 for item in flows if item.get("active"))), stat("runs", "最近运行", len(runs)), stat("failed", "其中失败", sum(map(failed, runs)))]}}


class QinglongAdapter(Service):
    adapter_id = "qinglong"

    def _login(self, instance: dict[str, Any]) -> str:
        client, secret = self.secret(instance, "client_id"), self.secret(instance, "client_secret")
        if not client or not secret:
            raise IntegrationError("credentials_required", "需要 Client ID 和 Client Secret。", 422)
        answer = self.ask(instance, "/open/auth/token", query={"client_id": client, "client_secret": secret})
        token = (answer.get("data") or {}).get("token") if isinstance(answer, dict) and answer.get("code") == 200 else None
        if not token:
            raise IntegrationError("authentication_failed", "青龙不接受这组 Client ID 和 Client Secret。", 401)
        return str(token)

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        answer = self.signed_in(instance, lambda: self._login(instance), lambda token: self.ask(instance, "/open/crons", query={"searchValue": ""}, headers={"Authorization": "Bearer " + token}), seconds=86400)
        data = answer.get("data") if isinstance(answer, dict) else None
        # Newer versions wrap the list with a total.
        jobs = [item for item in (data.get("data") if isinstance(data, dict) else data) or [] if isinstance(item, dict)]
        busy = [item for item in jobs if item.get("status") == 0]
        recent = sorted((item for item in jobs if number(item.get("last_running_time")) or number(item.get("last_execution_time"))), key=lambda item: -(number(item.get("last_execution_time")) or 0))
        return {"health": "ok", "job_count": len(jobs), "running_count": len(busy),
                "panel": {"kind": "service", "rows": [{"title": text(item.get("name") or item.get("command")), "value": "运行中", "tone": "busy"} for item in busy[:5]], "rows_label": "正在运行", "private": True,
                          "notes": [{"title": text(item.get("name") or item.get("command")), "time": when(item.get("last_execution_time")), "tone": "ok"} for item in recent[:6]], "notes_label": "最近运行", "empty": "还没有运行过任务",
                          "stats": [stat("jobs", "定时任务", len(jobs)), stat("running", "运行中", len(busy)), stat("off", "已禁用", sum(1 for item in jobs if item.get("isDisabled")))]}}


class OllamaAdapter(Service):
    adapter_id = "ollama"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        version = self.ask(instance, "/api/version")
        models = [item for item in self.ask(instance, "/api/tags").get("models") or [] if isinstance(item, dict)]
        active = [item for item in (self.maybe(instance, "/api/ps") or {}).get("models") or [] if isinstance(item, dict)]
        loaded = {item.get("name") for item in active}
        rows = [{"title": text(item.get("name")), "subtitle": "已载入", "value": number(item.get("size_vram")) or number(item.get("size")), "unit": "B", "tone": "ok"} for item in active]
        rows += [{"title": text(item.get("name")), "subtitle": text((item.get("details") or {}).get("parameter_size"), 20), "value": number(item.get("size")), "unit": "B"} for item in models if item.get("name") not in loaded]
        return {"health": "ok", "version": version.get("version"), "model_count": len(models), "running_model_count": len(active),
                "panel": {"kind": "service", "rows": rows[:8], "rows_label": "模型", "empty": "还没有下载模型",
                          "stats": [stat("models", "模型", len(models)), stat("running", "已载入", len(active)), stat("video", "占用显存", sum(number(item.get("size_vram")) or 0 for item in active), "B"),
                                    stat("size", "占用硬盘", sum(number(item.get("size")) or 0 for item in models), "B")]}}


SERVICES: tuple[type[Service], ...] = (
    ServarrAdapter, ProwlarrAdapter, JackettAdapter, SeerrAdapter, SubsonicAdapter, AudiobookshelfAdapter, PlexAdapter, Aria2Adapter, SabnzbdAdapter, NzbgetAdapter,
    MetubeAdapter, YtDlpWebuiAdapter, ImmichAdapter, OpenListAdapter, SyncthingAdapter, NextcloudAdapter, PaperlessAdapter, HomeAssistantAdapter, FrigateAdapter,
    AdGuardAdapter, PiholeAdapter, NginxProxyManagerAdapter, TraefikAdapter, LuckyAdapter, PortainerAdapter, UptimeKumaAdapter, ScrutinyAdapter, GiteaAdapter, N8nAdapter,
    QinglongAdapter, OllamaAdapter,
)
