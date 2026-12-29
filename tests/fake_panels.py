"""Stand-ins for the services that can show a panel, one address prefix each, for tests and previews.

The answers follow the formats in each project's own source (read in December 2026). Names are invented or
in the public domain.
"""
from __future__ import annotations

import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from tests.fake_services import png

KEY = "panel-key-for-tests"
USER, PASSWORD = "tester", "panel-password-for-tests"
NOW = time.time()


def iso(offset: float = 0) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW + offset))


def _series(index: int, title: str) -> dict:
    return {"id": index, "title": title, "statistics": {"episodeFileCount": 12 * index, "episodeCount": 12 * index, "sizeOnDisk": index * 18_000_000_000}}


SHOWS = ["第七码头", "长夜电台", "纸飞机"]
MUSIC = [("夜航", "北岸乐队"), ("雨线", "林间"), ("The Planets", "G. Holst"), ("旧港口", "北岸乐队"), ("四季", "A. Vivaldi")]


def answers(self: "Panels") -> dict:
    """(service, path) -> what it says; a function gets the query, the body and the headers."""
    ok = lambda value: (lambda q, b, h: value)  # noqa: E731
    subsonic = lambda **body: {"subsonic-response": {"status": "ok", "version": "1.16.1", "type": "navidrome", "serverVersion": "0.58.0", "openSubsonic": True, **body}}  # noqa: E731
    paths = {
        "sonarr": {
            "/api/v3/system/status": {"version": "4.0.15.2941"}, "/api/v3/series": [_series(index + 1, title) for index, title in enumerate(SHOWS)],
            "/api/v3/queue": {"page": 1, "totalRecords": 2, "records": [
                {"title": "S01E08.mkv", "size": 2_000_000_000, "sizeleft": 700_000_000, "timeleft": "00:06:12", "status": "downloading", "trackedDownloadStatus": "ok", "series": {"title": "第七码头"}, "episode": {"seasonNumber": 1, "episodeNumber": 8}},
                {"title": "S02E03.mkv", "size": 1_500_000_000, "sizeleft": 1_500_000_000, "timeleft": "1.02:00:00", "status": "paused", "trackedDownloadStatus": "warning", "series": {"title": "长夜电台"}, "episode": {"seasonNumber": 2, "episodeNumber": 3}}]},
            "/api/v3/wanted/missing": {"page": 1, "totalRecords": 14, "records": []}, "/api/v3/health": [{"source": "IndexerStatusCheck", "type": "warning", "message": "Indexers unavailable due to failures: Example"}],
            "/api/v3/calendar": [{"seriesId": index + 1, "seasonNumber": 1, "episodeNumber": 9 + index, "title": "x", "airDateUtc": iso(86400 * (index + 1)), "series": {"id": index + 1, "title": title}} for index, title in enumerate(SHOWS)]},
        "radarr": {
            "/api/v3/system/status": {"version": "5.27.5"}, "/api/v3/movie": [{"id": 1, "title": "将军号", "hasFile": True, "sizeOnDisk": 30_000_000_000, "statistics": {"movieFileCount": 1, "sizeOnDisk": 30_000_000_000}}, {"id": 2, "title": "北窗", "hasFile": False, "statistics": {"movieFileCount": 0, "sizeOnDisk": 0}}],
            "/api/v3/queue": {"totalRecords": 0, "records": []}, "/api/v3/wanted/missing": {"totalRecords": 1}, "/api/v3/health": [],
            "/api/v3/calendar": [{"id": 2, "title": "北窗", "digitalRelease": iso(5 * 86400), "inCinemas": iso(-90 * 86400)}]},
        "prowlarr": {
            "/api/v1/system/status": {"version": "2.0.5"}, "/api/v1/indexer": [{"id": 1, "name": "Example A", "enable": True}, {"id": 2, "name": "Example B", "enable": True}, {"id": 3, "name": "Example C", "enable": False}],
            "/api/v1/indexerstatus": [{"indexerId": 2, "disabledTill": iso(3600)}], "/api/v1/indexerstats": {"indexers": [{"indexerName": "Example A", "numberOfQueries": 840, "numberOfGrabs": 31}, {"indexerName": "Example B", "numberOfQueries": 120, "numberOfGrabs": 2}]}},
        "jackett": {"/api/v2.0/indexers/all/results/torznab/api": b'<?xml version="1.0" encoding="UTF-8"?><indexers><indexer id="a" configured="true"><title>Example A</title><type>private</type><caps/></indexer><indexer id="b" configured="true"><title>Example B</title><type>public</type><caps/></indexer></indexers>'},
        "jellyseerr": {
            "/api/v1/status": {"version": "2.7.3"}, "/api/v1/request/count": {"total": 41, "movie": 25, "tv": 16, "pending": 2, "approved": 39, "declined": 0, "processing": 5, "available": 34},
            "/api/v1/request": {"pageInfo": {"results": 2}, "results": [{"id": 9, "status": 1, "type": "movie", "media": {"tmdbId": 19, "status": 2}}, {"id": 8, "status": 2, "type": "tv", "media": {"tmdbId": 77, "status": 5}}]},
            "/api/v1/movie/19": {"title": "大都会", "posterPath": "/metropolis.jpg"}, "/api/v1/tv/77": {"name": "长夜电台", "posterPath": None}},
        "navidrome": {
            "/rest/ping": subsonic(), "/rest/getScanStatus": subsonic(scanStatus={"scanning": False, "count": 8421, "folderCount": 690}),
            "/rest/getArtists": subsonic(artists={"index": [{"name": "A", "artist": [{"id": "1", "name": "A. Vivaldi", "albumCount": 12}]}, {"name": "北", "artist": [{"id": "2", "name": "北岸乐队", "albumCount": 7}]}]}),
            "/rest/getAlbumList2": subsonic(albumList2={"album": [{"id": f"al-{index}", "name": name, "artist": artist, "coverArt": f"al-{index}"} for index, (name, artist) in enumerate(MUSIC)]}),
            "/rest/getNowPlaying": subsonic(nowPlaying={"entry": [{"id": "s1", "title": "夜航", "artist": "北岸乐队", "album": "旧港口", "duration": 252, "coverArt": "al-0", "username": "家人", "playerName": "音流 [Android]", "minutesAgo": 1, "state": "playing", "positionMs": 96000},
                                                                    {"id": "s2", "title": "雨线", "artist": "林间", "duration": 200, "coverArt": "al-1", "username": "家人", "minutesAgo": 55}]}),
            "/rest/getCoverArt": lambda q, b, h: png(len(q.get("id", [""])[0]) + sum(map(ord, q.get("id", [""])[0])), 90, 90)},
        "audiobookshelf": {
            "/api/libraries": {"libraries": [{"id": "lib_books", "name": "有声书", "mediaType": "book"}, {"id": "lib_pod", "name": "播客", "mediaType": "podcast"}]},
            "/api/libraries/lib_books/stats": {"totalItems": 214, "totalDuration": 7_344_000, "totalSize": 180_000_000_000}, "/api/libraries/lib_pod/stats": {"totalItems": 6, "totalDuration": 360_000, "totalSize": 4_000_000_000},
            "/api/libraries/lib_books/items": {"results": [{"id": "li_book0001", "addedAt": NOW * 1000, "media": {"coverPath": "/x.jpg", "metadata": {"title": "海底两万里", "authorName": "儒勒·凡尔纳"}}}]},
            "/api/libraries/lib_pod/items": {"results": [{"id": "li_pod00001", "addedAt": NOW * 1000 - 5000, "media": {"coverPath": None, "metadata": {"title": "夜谈", "author": "某电台"}}}]},
            "/api/users/online": {"usersOnline": [], "openSessions": [{"displayTitle": "海底两万里", "displayAuthor": "儒勒·凡尔纳", "libraryItemId": "li_book0001", "duration": 41000, "currentTime": 12300, "updatedAt": NOW * 1000, "deviceInfo": {"clientName": "Abs Android"}}]},
            "/api/items/li_book0001/cover": png(7, 90, 90)},
        "aria2": {"/jsonrpc": self.aria2},
        "sab": {"/sabnzbd/api": self.sabnzbd},
        "nzbget": {"/jsonrpc": lambda q, b, h: {"version": "1.1", "result": {"DownloadRate": 5_000_000, "RemainingSizeMB": 900, "DownloadPaused": False, "FreeDiskSpaceMB": 800_000} if b.get("method") == "status" else [{"NZBID": 3, "NZBName": "Example.File", "Status": "DOWNLOADING", "FileSizeMB": 2000, "RemainingSizeMB": 900}]}},
        "metube": {"/history": {"queue": [{"id": "a", "title": "港口延时摄影", "status": "downloading", "percent": 63.51, "speed": 4_200_000.0, "eta": 41, "msg": None, "error": None}], "pending": [],
                                "done": [{"title": "木工入门", "status": "finished", "percent": 100, "timestamp": int((NOW - 4000) * 1e9), "error": None}, {"title": "已删除的视频", "status": "error", "timestamp": int((NOW - 9000) * 1e9), "error": "gone"}]}},
        "ytdlp": {"/api/v1/running": [{"id": "1", "progress": {"process_status": 1, "percentage": "41.2%", "speed": 2_100_000, "eta": 75}, "info": {"title": "晨间音乐会", "created_at": iso()}}, {"id": "2", "progress": {"process_status": 2, "percentage": "-1", "speed": 0, "eta": 0}, "info": {"title": "旧港口", "created_at": iso(-7200)}}]},
        "immich": {
            "/api/server/version": {"major": 2, "minor": 3, "patch": 1}, "/api/server/storage": {"diskSizeRaw": 15_000_000_000_000, "diskUseRaw": 9_000_000_000_000, "diskAvailableRaw": 6_000_000_000_000, "diskUsagePercentage": 60},
            "/api/server/statistics": {"photos": 48210, "videos": 2210, "usage": 512_000_000_000, "usageByUser": [{"userId": "1", "userName": "爸爸", "photos": 30000, "videos": 1200, "usage": 320_000_000_000}, {"userId": "2", "userName": "妈妈", "photos": 18210, "videos": 1010, "usage": 192_000_000_000}]}},
        "openlist": {
            "/api/public/settings": {"code": 200, "data": {"version": "v4.1.6", "site_title": "OpenList"}}, "/api/auth/login": lambda q, b, h: {"code": 200, "data": {"token": KEY}} if b.get("password") == PASSWORD else {"code": 400, "message": "password is incorrect", "data": None},
            "/api/admin/storage/list": {"code": 200, "data": {"total": 3, "content": [{"mount_path": "/阿里云盘", "driver": "AliyundriveOpen", "status": "work", "disabled": False, "mount_details": {"total_space": 8_000, "used_space": 5_600, "free_space": 2_400}},
                                                                                     {"mount_path": "/115", "driver": "115 Cloud", "status": "refresh token is invalid", "disabled": False}, {"mount_path": "/本地", "driver": "Local", "status": "work", "disabled": True}]}},
            "/api/admin/task/upload/undone": {"code": 200, "data": [{"id": "1", "name": "upload"}]}, "/api/admin/task/copy/undone": {"code": 200, "data": None}, "/api/admin/task/offline_download/undone": {"code": 200, "data": []}},
        "syncthing": {
            "/rest/system/version": {"version": "v1.30.0"}, "/rest/system/status": {"myID": "ME"}, "/rest/system/connections": {"connections": {"ME": {"connected": False}, "PHONE": {"connected": True}, "LAPTOP": {"connected": False}}},
            "/rest/config/folders": [{"id": "p", "label": "照片", "paused": False}, {"id": "d", "label": "文档", "paused": True}], "/rest/db/status": {"state": "syncing", "globalBytes": 90_000_000_000, "needBytes": 9_000_000_000, "errors": 0}},
        "nextcloud": {"/ocs/v2.php/apps/serverinfo/api/v1/info": {"ocs": {"meta": {"statuscode": 200}, "data": {"nextcloud": {"system": {"version": "31.0.9.1", "freespace": 3_200_000_000_000, "apps": {"num_updates_available": 3}}, "storage": {"num_users": 4, "num_files": 182_004}, "shares": {"num_shares": 27}}, "activeUsers": {"last5minutes": 1, "last1hour": 2}}}}},
        "paperless": {"/api/statistics/": {"documents_total": 1304, "documents_inbox": 6, "tag_count": 22, "correspondent_count": 61, "document_file_type_counts": [{"mime_type": "application/pdf", "mime_type_count": 1204}, {"mime_type": "image/jpeg", "mime_type_count": 100}]}},
        "homeassistant": {"/api/config": {"version": "2026.12.3"}, "/api/states": [
            {"entity_id": "person.a", "state": "home", "attributes": {"friendly_name": "A"}}, {"entity_id": "person.b", "state": "not_home", "attributes": {}}, {"entity_id": "light.desk", "state": "on", "attributes": {}}, {"entity_id": "light.hall", "state": "off", "attributes": {}},
            {"entity_id": "switch.pump", "state": "on", "attributes": {}}, {"entity_id": "binary_sensor.balcony", "state": "on", "attributes": {"device_class": "door"}}, {"entity_id": "update.core", "state": "on", "attributes": {}},
            {"entity_id": "sensor.bed_humidity", "state": "48", "attributes": {"device_class": "humidity", "unit_of_measurement": "%", "friendly_name": "卧室湿度"}}, {"entity_id": "sensor.living_temperature", "state": "22.4", "attributes": {"device_class": "temperature", "unit_of_measurement": "°C", "friendly_name": "客厅温度"}},
            {"entity_id": "sensor.broken", "state": "unavailable", "attributes": {"device_class": "temperature"}}, {"entity_id": "lock.front", "state": "locked", "attributes": {"friendly_name": "大门"}}]},
        "frigate": {"/api/stats": {"cameras": {"front_door": {"camera_fps": 5.1, "detection_fps": 1.2}, "garage": {"camera_fps": 0.0, "detection_fps": 0}}, "detectors": {"ov": {"inference_speed": 11.4}}, "detection_fps": 1.2, "service": {"version": "0.16.2", "storage": {"/media/frigate/recordings": {"total": 900_000, "used": 410_000, "free": 490_000}}}},
                    "/api/events": [{"id": "1", "label": "person", "camera": "front_door", "start_time": NOW - 600, "end_time": NOW - 590}]},
        "adguard": {"/control/status": {"version": "v0.107.70", "protection_enabled": True}, "/control/stats": {"time_units": "hours", "num_dns_queries": 58210, "num_blocked_filtering": 9320, "avg_processing_time": 0.0134, "top_blocked_domains": [{"ads.example.com": 1200}, {"track.example.net": 640}],
                                                                                                                 "dns_queries": [900 + (index * 37) % 1800 for index in range(24)], "blocked_filtering": [120 + (index * 13) % 400 for index in range(24)]}},
        "pihole": {"/api/auth": lambda q, b, h: {"session": {"valid": True, "totp": False, "sid": KEY, "validity": 1800}} if b.get("password") == PASSWORD else (401, {"session": {"valid": False, "sid": None}}),
                   "/api/stats/summary": {"queries": {"total": 7497, "blocked": 3465, "percent_blocked": 34.5}, "clients": {"active": 10, "total": 22}, "gravity": {"domains_being_blocked": 104756}}, "/api/history": {"history": [{"timestamp": NOW - index * 600, "total": 40 + index % 30, "blocked": 9 + index % 7} for index in range(144)]},
                   "/api/stats/top_domains": {"domains": [{"domain": "ads.example.com", "count": 800}]}, "/api/dns/blocking": {"blocking": "disabled"}},
        "pihole5": {"/admin/api.php": lambda q, b, h: {"dns_queries_today": 1000, "ads_blocked_today": 100, "ads_percentage_today": 10.0, "unique_clients": 4, "domains_being_blocked": 90000, "status": "enabled", "top_ads": {"ads.example.com": 12}} if q.get("auth") == [PASSWORD] else []},
        "npm": {"/api/tokens": lambda q, b, h: {"token": KEY, "expires": iso(86400)} if b == {"identity": USER, "secret": PASSWORD} else (400, {"error": {"code": 400, "message": "Invalid email or password"}}),
                "/api/nginx/proxy-hosts": [{"id": 1, "domain_names": ["nas.example.com"], "enabled": True, "meta": {"nginx_online": True}}, {"id": 2, "domain_names": ["old.example.com"], "enabled": True, "meta": {"nginx_online": False, "nginx_err": "x"}}, {"id": 3, "domain_names": ["off.example.com"], "enabled": False, "meta": {}}],
                "/api/nginx/certificates": [{"id": 1, "nice_name": "nas.example.com", "domain_names": ["nas.example.com"], "expires_on": iso(86400 * 12.5)}, {"id": 2, "nice_name": "", "domain_names": ["old.example.com"], "expires_on": iso(86400 * 70.5)}], "/api/reports/hosts": {"proxy": 3, "redirection": 0, "stream": 2, "dead": 0}},
        "traefik": {"/api/overview": {"http": {"routers": {"total": 14, "warnings": 0, "errors": 1}, "services": {"total": 12, "warnings": 0, "errors": 0}, "middlewares": {"total": 4, "warnings": 0, "errors": 0}}}, "/api/version": {"Version": "3.6.4"}, "/api/http/routers": [{"name": "old@docker", "rule": "Host(`old.example.com`)", "status": "disabled"}]},
        "lucky": {"/api/reverseproxyrules": {"ret": 0, "data": [{"RuleKey": "r1", "RuleName": "家里", "Enable": True, "EnableTLS": True, "ListenPort": 16666, "ProxyList": [{"Key": "p1", "Enable": True, "Domains": ["emby.example.com"]}, {"Key": "p2", "Enable": False, "Domains": ["old.example.com"]}]}]}},
        "portainer": {"/api/system/status": {"Version": "2.33.1"}, "/api/endpoints": [{"Id": 1, "Name": "local", "Status": 1, "Snapshots": [{"RunningContainerCount": 23, "StoppedContainerCount": 4}]}, {"Id": 2, "Name": "nas-453", "Status": 2, "Snapshots": []}]},
        "kuma": {"/metrics": b'# HELP monitor_status Monitor Status (1 = UP, 0= DOWN, 2= PENDING, 3= MAINTENANCE)\nmonitor_response_time{monitor_id="1",monitor_name="\xe8\xb7\xaf\xe7\x94\xb1\xe5\x99\xa8",monitor_type="ping",monitor_url="null",monitor_hostname="192.168.2.1",monitor_port="null"} 2\nmonitor_status{monitor_id="1",monitor_name="\xe8\xb7\xaf\xe7\x94\xb1\xe5\x99\xa8",monitor_type="ping",monitor_url="null",monitor_hostname="192.168.2.1",monitor_port="null"} 1\nmonitor_response_time{monitor_id="2",monitor_name="Say \\"hi\\"",monitor_type="http",monitor_url="https://a.example",monitor_hostname="null",monitor_port="null"} -1\nmonitor_status{monitor_id="2",monitor_name="Say \\"hi\\"",monitor_type="http",monitor_url="https://a.example",monitor_hostname="null",monitor_port="null"} 0\nmonitor_status{monitor_id="3",monitor_name="All",monitor_type="group"} 1\n'},
        "scrutiny": {"/api/summary": {"success": True, "data": {"summary": {"0x1": {"device": {"wwn": "0x1", "device_name": "sda", "model_name": "WD80EFZZ", "device_status": 0}, "smart": {"temp": 36, "power_on_hours": 9000}}, "0x2": {"device": {"device_name": "sdb", "model_name": "ST8000VN004", "device_status": 1}, "smart": {"temp": 41}}}}}},
        "gitea": {"/api/v1/version": {"version": "1.25.2"}, "/api/v1/repos/search": ({"X-Total-Count": "37"}, {"ok": True, "data": [{"full_name": "home/notes", "updated_at": iso(-900), "open_issues_count": 2}]}), "/api/v1/notifications/new": {"new": 3}},
        "n8n": {"/api/v1/workflows": {"data": [{"id": "w1", "name": "每日备份", "active": True}, {"id": "w2", "name": "旧流程", "active": False}], "nextCursor": None}, "/api/v1/executions": {"data": [{"id": 5, "workflowId": "w1", "status": "error", "finished": False, "startedAt": iso(-300), "stoppedAt": iso(-290)}, {"id": 4, "workflowId": "w1", "status": "success", "finished": True, "startedAt": iso(-86700), "stoppedAt": iso(-86690)}]}},
        "qinglong": {"/open/auth/token": lambda q, b, h: {"code": 200, "data": {"token": KEY, "token_type": "Bearer", "expiration": NOW + 2_592_000}} if q.get("client_secret") == [PASSWORD] else {"code": 400, "message": "client_id或client_seret有误"},
                     "/open/crons": {"code": 200, "data": {"total": 3, "data": [{"id": 1, "name": "签到", "status": 0, "isDisabled": 0, "last_execution_time": NOW - 30, "last_running_time": 12}, {"id": 2, "name": "备份", "status": 1, "isDisabled": 0, "last_execution_time": NOW - 4000, "last_running_time": 90}, {"id": 3, "name": "旧任务", "status": 1, "isDisabled": 1}]}}},
        "ollama": {"/api/version": {"version": "0.14.2"}, "/api/tags": {"models": [{"name": "qwen3:8b", "size": 5_200_000_000, "details": {"parameter_size": "8.2B"}}, {"name": "bge-m3", "size": 1_200_000_000, "details": {"parameter_size": "567M"}}]}, "/api/ps": {"models": [{"name": "qwen3:8b", "size": 6_000_000_000, "size_vram": 6_000_000_000}]}},
        "plex": {
            "/identity": b'<MediaContainer version="1.42.2" machineIdentifier="m"/>', "/library/sections": b'<MediaContainer><Directory key="1" title="\xe7\x94\xb5\xe5\xbd\xb1" type="movie"/></MediaContainer>',
            "/status/sessions": '<MediaContainer size="1"><Video type="episode" title="潮汐表" grandparentTitle="第七码头" parentIndex="1" index="6" duration="3000000" viewOffset="849000" grandparentThumb="/library/metadata/12/thumb/1700000000"><User title="家人"/><Player title="客厅电视" state="playing"/><TranscodeSession videoDecision="transcode"/></Video></MediaContainer>'.encode(),
            "/library/recentlyAdded": '<MediaContainer><Video title="大都会" year="1927" thumb="/library/metadata/13/thumb/1700000001"/></MediaContainer>'.encode(), "/library/metadata/13/thumb/1700000001": png(3), "/library/metadata/12/thumb/1700000000": png(4)},
    }
    return {(service, path): value if callable(value) else ok(value) for service, table in paths.items() for path, value in table.items()}


# How each service wants to be asked; a wrong key is answered the way the service does it.
def allowed(service: str, path: str, query: dict, headers: dict, body: dict) -> bool:
    def bearer(prefix: str = "Bearer ") -> bool:
        return headers.get("authorization") == prefix + KEY

    def basic(user: str, password: str) -> bool:
        import base64
        return headers.get("authorization") == "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()

    if path in {"/api/auth/login", "/api/public/settings", "/api/auth", "/api/tokens", "/open/auth/token", "/api/server/version", "/admin/api.php", "/identity"} or path.startswith("/api/v1/version"):
        return True
    return {
        "sonarr": lambda: headers.get("x-api-key") == KEY, "radarr": lambda: headers.get("x-api-key") == KEY, "prowlarr": lambda: headers.get("x-api-key") == KEY, "jellyseerr": lambda: headers.get("x-api-key") == KEY,
        "portainer": lambda: headers.get("x-api-key") == KEY, "immich": lambda: headers.get("x-api-key") == KEY, "syncthing": lambda: headers.get("x-api-key") == KEY, "n8n": lambda: headers.get("x-n8n-api-key") == KEY,
        "audiobookshelf": bearer, "homeassistant": bearer, "npm": bearer, "qinglong": bearer, "paperless": lambda: bearer("Token "), "gitea": lambda: bearer("token "), "openlist": lambda: bearer(""), "lucky": lambda: bearer(""),
        "pihole": lambda: headers.get("x-ftl-sid") == KEY, "adguard": lambda: basic(USER, PASSWORD), "nzbget": lambda: basic(USER, PASSWORD), "nextcloud": lambda: basic(USER, PASSWORD) or headers.get("nc-token") == KEY, "kuma": lambda: basic("", KEY),
        "plex": lambda: headers.get("x-plex-token") == KEY,
    }.get(service, lambda: True)()


class Panels:
    def __init__(self, port: int = 0, only: str = ""):
        """With only="navidrome" the address is that service itself, without a prefix."""
        self.requests: list[tuple[str, str]] = []
        self.paused: set[str] = set()
        self.token_logins = 0
        table = self.table = answers(self)
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def reply(self, value, status=200, extra=None):
                body = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode()
                kind = "image/png" if body[:4] == b"\x89PNG" else "text/plain" if isinstance(value, bytes) else "application/json"
                self.send_response(status)
                for key, item in {"Content-Type": kind, "Content-Length": str(len(body)), **(extra or {})}.items():
                    self.send_header(key, item)
                self.end_headers()
                self.wfile.write(body)

            def handle_any(self):
                url = urlsplit(self.path)
                _, service, rest = (f"/{only}" * bool(only) + url.path + "/").split("/", 2)
                path, query = "/" + rest.rstrip("/"), parse_qs(url.query, keep_blank_values=True)
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                headers = {key.lower(): value for key, value in self.headers.items()}
                body = json.loads(raw) if raw else {}
                owner.requests.append((service, path))
                # Django wants the slash at the end and redirects without it.
                if service == "paperless" and not url.path.endswith("/"):
                    return self.reply(b"", 301, {"Location": url.path + "/"})
                if re.fullmatch(r"/api/v3/mediacover/\d+/poster-250\.jpg", path) and headers.get("x-api-key") == KEY:
                    return self.reply(png(int(path.split("/")[4]) * 7, 60, 90))
                found = table.get((service, path)) or (table.get((service, path + "/")))
                if service == "navidrome" and not owner.subsonic(query):
                    return self.reply({"subsonic-response": {"status": "failed", "version": "1.16.1", "error": {"code": 40, "message": "Wrong username or password"}}})
                if service == "jackett" and query.get("apikey") != [KEY]:
                    return self.reply(b'<?xml version="1.0" encoding="UTF-8"?><error code="100" description="Invalid API Key"/>')
                if not allowed(service, path, query, headers, body):
                    return self.reply({"message": "unauthorized"}, 401)
                if found is None:
                    return self.reply({"message": "not found"}, 404)
                value = found(query, body, headers)
                if isinstance(value, tuple) and isinstance(value[0], dict):
                    return self.reply(value[1], 200, value[0])
                self.reply(value[1], value[0]) if isinstance(value, tuple) else self.reply(value)

            do_GET = do_POST = handle_any

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def __enter__(self) -> "Panels":
        return self

    def __exit__(self, *args) -> None:
        self.close()

    @staticmethod
    def subsonic(query: dict) -> bool:
        import hashlib
        value = {key: item[0] for key, item in query.items()}
        return value.get("u") == USER and value.get("t") == hashlib.md5((PASSWORD + value.get("s", "")).encode()).hexdigest() and value.get("f") == "json"

    def aria2(self, query, body, headers):
        params = body.get("params") or []
        if not params or params[0] != f"token:{KEY}":
            return 400, {"id": body.get("id"), "jsonrpc": "2.0", "error": {"code": 1, "message": "Unauthorized"}}
        method, paused = body["method"].partition(".")[2], "2089b05ecca3d829" in self.paused
        if method in {"pause", "unpause"}:
            (self.paused.add if method == "pause" else self.paused.discard)(params[1])
            return {"id": 1, "jsonrpc": "2.0", "result": params[1]}
        task = {"gid": "2089b05ecca3d829", "status": "paused" if paused else "active", "totalLength": "2000000000", "completedLength": "700000000", "downloadSpeed": "0" if paused else "6200000", "uploadSpeed": "0", "files": [{"path": "/downloads/雪线以上.mkv", "uris": []}]}
        return {"id": 1, "jsonrpc": "2.0", "result": {"getGlobalStat": {"downloadSpeed": "0" if paused else "6200000", "uploadSpeed": "0", "numActive": "0" if paused else "1", "numWaiting": "1" if paused else "0", "numStopped": "4"},
                                                     "tellActive": [] if paused else [task], "tellWaiting": [task] if paused else []}[method]}

    def sabnzbd(self, query, body, headers):
        value = {key: item[0] for key, item in query.items()}
        if value.get("apikey") != KEY:
            return b"API Key Incorrect"
        if value.get("mode") == "history":
            return {"history": {"slots": [{"name": "Example.Done", "status": "Completed", "completed": int(NOW - 3000)}]}}
        if value.get("name") in {"pause", "resume"}:
            (self.paused.add if value["name"] == "pause" else self.paused.discard)(value.get("value"))
            return {"status": True, "nzo_ids": [value.get("value")]}
        return {"queue": {"version": "4.5.5", "paused": False, "kbpersec": "5120.00", "mbleft": "1400.5", "noofslots": 1, "noofslots_total": 1, "diskspace1": "812.4",
                          "slots": [{"nzo_id": "SABnzbd_nzo_p86tgx", "filename": "Example.File", "percentage": "30", "timeleft": "0:04:40", "status": "Paused" if "SABnzbd_nzo_p86tgx" in self.paused else "Downloading", "mb": "2000", "mbleft": "1400"}]}}
