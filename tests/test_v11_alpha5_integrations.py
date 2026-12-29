"""New integrations (NextEmby, NovaEmby, CloudDrive2, Nezha, OpenList, Synology DSM) and torrent deletion."""
from __future__ import annotations

import json
import time
import unittest
import urllib.parse
from contextlib import contextmanager
from unittest import mock

from app.services.integration_engine import adapters as A, service_adapters
from app.services.integration_engine.catalog import get_provider
from app.services.integration_engine.http import IntegrationError


def instance(base="http://nas.lan:1234", **credentials):
    return {"base_url": base, "credentials": credentials, "settings": {}}


class Router:
    """Answers request_json/request_bytes by path; records calls."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def json(self, base, path, *, method="GET", headers=None, data=None, timeout=8.0, verify_tls=True, max_bytes=0, query=None):
        self.calls.append((method, path, dict(headers or {}), data, dict(query or {})))
        answer = self.routes.get((method, path)) or self.routes.get(path)
        if answer is None:
            raise IntegrationError("upstream_http_error", "HTTP 404", upstream_status=404)
        return answer(headers or {}, data, query or {}) if callable(answer) else answer

    def bytes(self, url, *, method="GET", headers=None, data=None, timeout=8.0, verify_tls=True, max_bytes=0, accepted_statuses=None):
        path = urllib.parse.urlsplit(url).path
        self.calls.append((method, path, dict(headers or {}), data, {}))
        answer = self.routes.get((method, path)) or self.routes.get(path)
        if answer is None:
            raise IntegrationError("upstream_http_error", "HTTP 404", upstream_status=404)
        return answer(headers or {}, data) if callable(answer) else answer

    @contextmanager
    def patch(self):
        with mock.patch.multiple(A, request_json=self.json, request_bytes=self.bytes), mock.patch.multiple(service_adapters, request_json=self.json, request_bytes=self.bytes):
            yield


def varint(value):
    out = b""
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out += bytes([byte | 0x80])
        else:
            return out + bytes([byte])


class EmbyCompatibleTests(unittest.TestCase):
    def test_full_and_public_only(self):
        router = Router({"/System/Info": {"Version": "4.7.6", "ServerName": "NextEmby"},
                         "/Sessions": [{"UserName": "a", "NowPlayingItem": {"Name": "Film"}}, {"UserName": "b"}],
                         "/Items/Counts": {"MovieCount": 3, "SeriesCount": 2}})
        with router.patch():
            result = A.ADAPTERS["emby_compatible"].collect(instance(api_key="k"))
        self.assertEqual((result["version"], result["active_sessions"], result["media_total_items"], result["api_key_accepted"]), ("4.7.6", 1, 5, True))
        router = Router({"/System/Info/Public": {"Version": "0.17.7", "ServerName": "NovaEmby"}})
        with router.patch():
            result = A.ADAPTERS["emby_compatible"].collect(instance(api_key="wrong"))
        self.assertEqual((result["version"], result["api_key_accepted"]), ("0.17.7", False))
        self.assertNotIn("active_sessions", result)


class CloudDrive2Tests(unittest.TestCase):
    def test_tasks_and_version_over_grpc_web(self):
        message = b"\x08" + varint(3) + b"\x10" + varint(12) + b"\x1a" + varint(5) + b"0.9.5" + b"\x28\x01" + b"\x30" + varint(2)
        trailer = b"grpc-status:0\r\ngrpc-message:\r\n"
        body = b"\x00" + len(message).to_bytes(4, "big") + message + b"\x80" + len(trailer).to_bytes(4, "big") + trailer

        def answer(headers, data):
            self.assertEqual(headers["Authorization"], "Bearer tok")
            self.assertEqual(data, b"\x00\x00\x00\x00\x00")
            return 200, {"Content-Type": "application/grpc-web+proto"}, body

        router = Router({("POST", "/clouddrive.CloudDriveFileSrv/GetAllTasksCount"): answer})
        with router.patch():
            result = A.ADAPTERS["clouddrive2"].collect(instance(token="tok"))
        self.assertEqual([item["value"] for item in result.pop("panel")["stats"]], [3, 12, 2])
        self.assertEqual(result, {"health": "ok", "version": "0.9.5", "download_count": 3, "upload_count": 12,
                                  "copy_task_count": 2, "has_update": True})

    def test_bad_token(self):
        trailer = b"grpc-status:16\r\n"
        router = Router({("POST", "/clouddrive.CloudDriveFileSrv/GetAllTasksCount"): (200, {}, b"\x80" + len(trailer).to_bytes(4, "big") + trailer)})
        with router.patch(), self.assertRaises(IntegrationError) as caught:
            A.ADAPTERS["clouddrive2"].collect(instance(token="bad"))
        self.assertEqual(caught.exception.code, "authentication_failed")
        with self.assertRaises(IntegrationError):
            A.ADAPTERS["clouddrive2"].collect(instance())
        with self.assertRaises(IntegrationError):
            A.protobuf_fields(b"\x08\xff")


class NezhaTests(unittest.TestCase):
    def test_v1_with_login(self):
        now = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + "Z"
        router = Router({("POST", "/api/v1/login"): {"success": True, "data": {"token": "jwt"}},
                         "/api/v1/server": lambda headers, data, query: {"success": True, "data": [
                             {"name": "hk", "last_active": now, "host": {"mem_total": 1000, "disk_total": 100},
                              "state": {"cpu": 20.0, "mem_used": 250, "disk_used": 50, "net_in_speed": 100, "net_out_speed": 10}},
                             {"name": "old", "last_active": "2020-01-01T00:00:00Z", "host": {}, "state": {"cpu": 99}}]}
                         if headers.get("Authorization") == "Bearer jwt" else {"success": False}})
        with router.patch():
            result = A.ADAPTERS["nezha"].collect(instance(username="admin", password="pw"))
        self.assertEqual((result["api_version"], result["server_count"], result["online_count"], result["average_cpu"], result["net_in_speed"]),
                         ("v1", 2, 1, 20.0, 100))
        self.assertEqual(result["servers"][0]["memory_percent"], 25.0)

    def test_v0_token_fallback(self):
        router = Router({"/api/v1/server/details": lambda headers, data, query: {"code": 0, "result": [
            {"name": "a", "last_active": int(time.time()), "host": {"MemTotal": 200}, "status": {"CPU": 5, "MemUsed": 50}}]}
            if headers.get("Authorization") == "v0token" else {"code": 403}})
        with router.patch():
            result = A.ADAPTERS["nezha"].collect(instance(token="v0token"))
        self.assertEqual((result["api_version"], result["online_count"], result["servers"][0]["memory_percent"]), ("v0", 1, 25.0))


class OpenListTests(unittest.TestCase):
    def test_storages_with_login(self):
        router = Router({"/api/public/settings": {"code": 200, "data": {"version": "v4.0.9", "site_title": "OpenList"}},
                         ("POST", "/api/auth/login"): {"code": 200, "data": {"token": "t1"}},
                         "/api/admin/storage/list": lambda headers, data, query: {"code": 200, "data": {"content": [
                             {"mount_path": "/115", "driver": "115 Cloud", "status": "work"},
                             {"mount_path": "/ali", "driver": "AliyundriveOpen", "status": "refresh token is invalid"},
                             {"mount_path": "/off", "driver": "Local", "status": "", "disabled": True}]}}
                         if headers.get("Authorization") == "t1" else {"code": 401}})
        with router.patch():
            result = A.ADAPTERS["openlist"].collect(instance(username="admin", password="pw"))
        self.assertEqual((result["version"], result["storage_count"], result["storage_error_count"], result["storage_disabled_count"]), ("v4.0.9", 3, 1, 1))

    def test_version_only_without_credentials(self):
        router = Router({"/api/public/settings": {"code": 200, "data": {"version": "v3.40.0"}}})
        with router.patch():
            result = A.ADAPTERS["openlist"].collect(instance())
        self.assertEqual(result["version"], "v3.40.0")
        self.assertNotIn("storage_count", result)


class SynologyTests(unittest.TestCase):
    def routes(self, calls):
        def entry(headers, data, query):
            calls.append(query["api"] + "." + query["method"])
            answers = {
                "SYNO.API.Auth.login": {"success": True, "data": {"sid": "S1"}} if query.get("passwd") == "pw" else {"success": False, "error": {"code": 403}},
                "SYNO.Core.System.info": {"success": True, "data": {"model": "DS920+", "firmware_ver": "DSM 7.2.2", "sys_temp": 41, "up_time": "100:00:00"}},
                "SYNO.Core.System.Utilization.get": {"success": True, "data": {"cpu": {"user_load": 7, "system_load": 3, "other_load": 1},
                                                                               "memory": {"real_usage": 35}, "network": [{"device": "total", "rx": 1000, "tx": 200}]}},
                "SYNO.Storage.CGI.Storage.load_info": {"success": True, "data": {"volumes": [
                    {"id": "volume_1", "status": "normal", "size": {"total": "1000", "used": "400"}},
                    {"id": "volume_2", "status": "degraded", "size": {"total": "1000", "used": "600"}}]}},
                "SYNO.API.Auth.logout": {"success": True},
            }
            return answers[query["api"] + "." + query["method"]]
        return Router({"/webapi/entry.cgi": entry})

    def test_collects_and_signs_out(self):
        calls = []
        with self.routes(calls).patch():
            result = A.ADAPTERS["synology_dsm"].collect(instance(username="monitor", password="pw"))
        self.assertEqual((result["model"], result["cpu_percent"], result["memory_percent"], result["volume_used_percent"], result["volume_problem_count"]),
                         ("DS920+", 11, 35, 50.0, 1))
        self.assertEqual(calls[-1], "SYNO.API.Auth.logout")

    def test_two_step_accounts_are_explained(self):
        with self.routes([]).patch(), self.assertRaises(IntegrationError) as caught:
            A.ADAPTERS["synology_dsm"].collect(instance(username="monitor", password="nope"))
        self.assertEqual(caught.exception.code, "two_factor_required")


class TorrentDeleteTests(unittest.TestCase):
    HASH = "a" * 40

    def test_qbittorrent_delete_and_old_pause_names(self):
        calls = []

        def call(self_, inst, path, method="GET", data=None, cookie=None):
            calls.append((path, data))
            if path.endswith("/stop"):
                raise IntegrationError("upstream_http_error", "HTTP 404", upstream_status=404)
            return "", {}

        adapter = A.ADAPTERS["qbittorrent"]
        with mock.patch.object(A.QBittorrentAdapter, "_call", call), mock.patch.object(A.QBittorrentAdapter, "_login", lambda self_, inst: "SID=1"):
            result = adapter.action(instance(), "delete", {"hashes": [self.HASH], "delete_files": True})
            self.assertEqual(calls[-1], ("/api/v2/torrents/delete", {"hashes": self.HASH, "deleteFiles": "true"}))
            self.assertTrue(result["files_deleted"])
            adapter.action(instance(), "delete", {"hashes": [self.HASH]})
            self.assertEqual(calls[-1][1]["deleteFiles"], "false", "files are kept unless asked")
            adapter.action(instance(), "pause", {"hashes": [self.HASH]})
            self.assertEqual([path for path, _ in calls[-2:]], ["/api/v2/torrents/stop", "/api/v2/torrents/pause"], "qBittorrent 4.x falls back")
        with self.assertRaises(IntegrationError):
            adapter.action(instance(), "delete", {"hashes": ["not-a-hash"]})

    def test_transmission_remove(self):
        seen = []
        with mock.patch.object(A.TransmissionAdapter, "_rpc", lambda self_, inst, method, arguments=None: seen.append((method, arguments)) or {}):
            A.ADAPTERS["transmission"].action(instance(), "delete", {"ids": [3], "delete_files": True})
        self.assertEqual(seen, [("torrent-remove", {"ids": [3], "delete-local-data": True})])
        with self.assertRaises(IntegrationError):
            A.ADAPTERS["transmission"].action(instance(), "delete", {"ids": [True]})

    def test_catalog(self):
        self.assertIn("delete", get_provider("qbittorrent").actions)
        for provider in ("nextemby", "novaemby", "clouddrive2", "nezha", "openlist", "synology_dsm"):
            self.assertIn(get_provider(provider).adapter, A.ADAPTERS)


if __name__ == "__main__":
    unittest.main()
