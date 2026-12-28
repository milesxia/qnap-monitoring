"""Emby, MoviePilot and Transmission as the panel sees them: one small HTTP server for tests and previews.

The answers follow the services' own API formats; the titles are public-domain films and invented names.
"""
from __future__ import annotations

import json
import struct
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

EMBY_KEY, PILOT_KEY = "emby-key-for-tests", "pilot-key-for-tests"
FILMS = [("大都会", 1927), ("诺斯费拉图", 1922), ("将军号", 1926), ("月球旅行记", 1902), ("摩登时代的钟", 1931), ("城市之夜", 1931),
         ("星海邮差", 2025), ("北窗", 2024), ("第七码头", 2026), ("雪线以上", 2025), ("长夜电台", 2026), ("纸飞机", 2023)]
TICK = 10_000_000


def png(seed: int, width: int = 60, height: int = 90) -> bytes:
    """A small two-tone picture, different for every title."""
    top, low = ((seed * 53) % 200 + 30, (seed * 97) % 160 + 40, (seed * 31) % 180 + 50), ((seed * 29) % 90 + 20, (seed * 61) % 80 + 20, (seed * 83) % 90 + 30)
    rows = b""
    for y in range(height):
        part = y / height
        row = bytes(round(a * (1 - part) + b * part) for a, b in zip(top, low))
        rows += b"\0" + row * width

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


class Services:
    def __init__(self, port: int = 0, watching: bool = True):
        self.watching = watching
        self.requests: list[str] = []
        self.torrents = [
            {"id": 1, "name": "Metropolis.1927.2160p.Restored", "status": 4, "percentDone": 0.427, "rateDownload": 11_400_000, "rateUpload": 210_000, "eta": 1460},
            {"id": 2, "name": "北窗.S01.1080p", "status": 4, "percentDone": 0.08, "rateDownload": 3_100_000, "rateUpload": 0, "eta": 9200},
            {"id": 3, "name": "The.General.1926", "status": 6, "percentDone": 1, "rateDownload": 0, "rateUpload": 640_000, "eta": -1},
            {"id": 4, "name": "雪线以上.S02E04", "status": 0, "percentDone": 0.61, "rateDownload": 0, "rateUpload": 0, "eta": -1},
            {"id": 5, "name": "Nosferatu.1922", "status": 6, "percentDone": 1, "rateDownload": 0, "rateUpload": 0, "eta": -1}]
        services = self

        class Handler(BaseHTTPRequestHandler):
            def answer(self, value, status=200, kind="application/json"):
                body = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode()
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                url = urlsplit(self.path)
                services.requests.append(url.path)
                if url.path.startswith("/api/v1/"):
                    query = parse_qs(url.query)
                    if self.headers.get("X-API-KEY") != PILOT_KEY:
                        return self.answer({"detail": "token校验不通过"}, 403)
                    # As on versions that keep the dashboard for signed-in users.
                    if url.path == "/api/v1/dashboard/statistic":
                        return self.answer({"detail": "token校验不通过"}, 403)
                    if url.path.endswith("2") and query.get("token") != [PILOT_KEY]:
                        return self.answer({"detail": "token校验不通过"}, 401)
                    value = services.pilot(url.path)
                    return self.answer(value if value is not None else {"detail": "Not Found"}, 200 if value is not None else 404)
                if url.path.endswith("/Images/Primary"):
                    return self.answer(png(int(url.path.split("/")[2])), kind="image/png")
                if self.headers.get("X-Emby-Token") != EMBY_KEY:
                    return self.answer({}, 401)
                value = services.emby(url.path)
                return self.answer(value if value is not None else {}, 200 if value is not None else 404)

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if self.path != "/transmission/rpc":
                    return self.answer({}, 404)
                if self.headers.get("X-Transmission-Session-Id") != "s1":
                    self.send_response(409)
                    self.send_header("X-Transmission-Session-Id", "s1")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return None
                call = json.loads(raw)
                rows = services.torrents
                if call["method"] == "session-stats":
                    value = {"downloadSpeed": sum(r["rateDownload"] for r in rows), "uploadSpeed": sum(r["rateUpload"] for r in rows), "activeTorrentCount": 3, "pausedTorrentCount": 1}
                elif call["method"] in ("torrent-stop", "torrent-start"):
                    for row in rows:
                        if row["id"] in call["arguments"]["ids"]:
                            row.update({"status": 0, "rateDownload": 0} if call["method"] == "torrent-stop" else {"status": 4, "rateDownload": 2_000_000})
                    value = {}
                else:
                    value = {"torrents": rows}
                return self.answer({"result": "success", "arguments": value})

            def log_message(self, *args):
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()

    def emby(self, path):
        if path in ("/System/Info", "/System/Info/Public"):
            return {"Version": "4.9.1.80", "ServerName": "embyserver"}
        if path == "/Items/Counts":
            return {"MovieCount": 496, "SeriesCount": 212, "EpisodeCount": 7370, "SongCount": 0}
        if path == "/Users":
            return [{"Name": "家人"}, {"Name": "客厅"}]
        if path == "/Library/VirtualFolders":
            return [{"Name": "电影", "CollectionType": "movies"}, {"Name": "剧集", "CollectionType": "tvshows"}]
        if path == "/Items":
            return {"Items": [{"Id": str(100 + i), "Name": name, "ProductionYear": year, "Type": "Movie", "ImageTags": {"Primary": "x"}} for i, (name, year) in enumerate(FILMS)]}
        if path == "/Sessions":
            idle = [{"UserName": "家人", "DeviceName": "手机"}]
            if not self.watching:
                return idle
            at = int(time.time()) % 3000
            return idle + [
                {"UserName": "客厅", "DeviceName": "客厅电视", "Client": "Emby for Android TV",
                 "NowPlayingItem": {"Id": "900", "Name": "潮汐表", "SeriesName": "第七码头", "SeriesId": "108", "ParentIndexNumber": 1, "IndexNumber": 6, "RunTimeTicks": 3000 * TICK},
                 "PlayState": {"PositionTicks": at * TICK, "IsPaused": False, "PlayMethod": "DirectStream"}},
                {"UserName": "家人", "DeviceName": "iPad", "Client": "Infuse",
                 "NowPlayingItem": {"Id": "100", "Name": "大都会", "RunTimeTicks": 9180 * TICK},
                 "PlayState": {"PositionTicks": 4100 * TICK, "IsPaused": True, "PlayMethod": "Transcode"}, "TranscodingInfo": {"VideoCodec": "h264"}}]
        return None

    def pilot(self, path):
        poster = "https://image.tmdb.org/t/p/original/example%d.jpg"
        return {
            "/api/v1/system/ping": {"success": True}, "/api/v1/dashboard/system": {},
            "/api/v1/dashboard/statistic2": {"movie_count": 496, "tv_count": 212, "episode_count": 7370, "user_count": 2},
            "/api/v1/dashboard/storage": {"total_storage": 32 * 1024 ** 4, "used_storage": 21.4 * 1024 ** 4},
            "/api/v1/dashboard/downloader": {"download_speed": 14_500_000, "upload_speed": 850_000, "free_space": 9 * 1024 ** 4},
            "/api/v1/dashboard/schedule": [{"id": "subscribe_search", "name": "订阅搜索补全", "status": "等待", "next_run": "2 小时"}],
            "/api/v1/download/": [{"hash": "a" * 40, "title": "Metropolis.1927.2160p", "progress": 42.7, "state": "downloading", "dlspeed": "10.9 MB", "left_time": "24 分钟",
                                   "media": {"title": "大都会", "image": poster % 1}},
                                  {"hash": "b" * 40, "title": "Beichuang.S01", "progress": 8, "state": "downloading", "dlspeed": "3.0 MB", "left_time": "2 小时 33 分",
                                   "media": {"title": "北窗", "season": "S01", "episode": "E01-E12", "image": "http://192.168.1.1/private.png"}}],
            "/api/v1/subscribe/": [{"id": 1, "name": "第七码头", "year": "2026", "type": "电视剧", "season": 1, "total_episode": 12, "lack_episode": 6, "poster": poster % 3},
                                   {"id": 2, "name": "长夜电台", "year": "2026", "type": "电视剧", "season": 2, "total_episode": 24, "lack_episode": 20, "poster": poster % 4},
                                   {"id": 3, "name": "星海邮差", "year": "2025", "type": "电影", "poster": poster % 5}],
            "/api/v1/history/transfer": {"success": True, "data": {"total": 2, "list": [
                {"title": "第七码头", "seasons": "S01", "episodes": "E06", "date": "2026-12-28 09:12:40", "status": True},
                {"title": "雪线以上", "seasons": "S02", "episodes": "E03", "date": "2026-12-27 22:40:02", "status": False, "errmsg": "目标目录不可写"}]}},
            "/api/v1/transfer/queue": [],
        }.get(path)
