from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.parse
from pathlib import Path
from typing import Any

from app.services.integration_engine.http import (
    IntegrationError, basic_auth, bounded_list, join_url, parse_xml, request_bytes,
    request_json, request_text, safe_json,
)


class Adapter:
    adapter_id = "base"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    def action(self, instance: dict[str, Any], action: str, payload: dict[str, Any]) -> dict[str, Any]:
        raise IntegrationError("action_not_supported", "这个集成不支持请求的操作。", 400)

    @staticmethod
    def base(instance: dict[str, Any]) -> str:
        return str(instance.get("base_url") or "").rstrip("/")

    @staticmethod
    def creds(instance: dict[str, Any]) -> dict[str, Any]:
        value = instance.get("credentials")
        return value if isinstance(value, dict) else {}

    @staticmethod
    def settings(instance: dict[str, Any]) -> dict[str, Any]:
        value = instance.get("settings")
        return value if isinstance(value, dict) else {}

    @staticmethod
    def tls(instance: dict[str, Any]) -> bool:
        return bool(Adapter.settings(instance).get("verify_tls", True))

    @staticmethod
    def timeout(instance: dict[str, Any]) -> float:
        try:
            return max(2.0, min(float(Adapter.settings(instance).get("timeout_seconds", 8)), 30.0))
        except (TypeError, ValueError):
            return 8.0


class HealthAdapter(Adapter):
    adapter_id = "health"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        base = self.base(instance)
        if not base:
            raise IntegrationError("base_url_required", "需要填写服务地址。", 422)
        settings = self.settings(instance)
        path = str(settings.get("health_path") or "/")
        headers: dict[str, str] = {}
        creds = self.creds(instance)
        if creds.get("bearer_token"):
            headers["Authorization"] = "Bearer " + str(creds["bearer_token"])
        elif creds.get("username") is not None:
            headers["Authorization"] = basic_auth(str(creds.get("username", "")), str(creds.get("password", "")))
        started = time.monotonic()
        request_bytes(join_url(base, path), headers=headers, timeout=self.timeout(instance), verify_tls=self.tls(instance), max_bytes=256_000)
        result: dict[str, Any] = {"health": "ok", "health_path": path}
        metrics_path = settings.get("metrics_path")
        if metrics_path:
            raw = request_text(base, str(metrics_path), headers=headers, timeout=self.timeout(instance), verify_tls=self.tls(instance), max_bytes=512_000)
            result["metrics"] = parse_prometheus_metrics(raw)
        json_path = settings.get("json_path")
        if json_path:
            token = creds.get("bearer_token")
            json_headers = {"Authorization": "Bearer " + str(token)} if token else headers
            result["custom_json"] = safe_json(request_json(base, str(json_path), headers=json_headers,
                                                             timeout=self.timeout(instance), verify_tls=self.tls(instance)))
        result["latency_ms"] = int((time.monotonic() - started) * 1000)
        return result


class QnapLocalAdapter(Adapter):
    adapter_id = "qnap_local"

    def collect_from_summary(self, summary: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(summary, dict):
            raise IntegrationError("qnap_metrics_unavailable", "本机 QNAP 的监控数据不可用。")
        hardware = summary.get("hardware") if isinstance(summary.get("hardware"), dict) else {}
        system = summary.get("system") if isinstance(summary.get("system"), dict) else {}
        storage = summary.get("storage") if isinstance(summary.get("storage"), dict) else {}
        network = summary.get("network") if isinstance(summary.get("network"), dict) else {}
        cpu = summary.get("cpu") if isinstance(summary.get("cpu"), dict) else {}
        memory = summary.get("memory") if isinstance(summary.get("memory"), dict) else {}
        return {
            "health": "ok" if summary.get("status", "ok") not in {"error", "unavailable"} else "degraded",
            "version": summary.get("version"),
            "model": system.get("model") or summary.get("model"),
            "firmware": system.get("firmware") or summary.get("firmware"),
            "hostname": summary.get("hostname") or system.get("hostname"),
            "cpu_percent": cpu.get("percent", summary.get("cpu_percent")),
            "memory_percent": memory.get("percent", summary.get("memory_percent")),
            "storage_used_percent": storage.get("used_percent"),
            "system_temperature": hardware.get("system_temperature", hardware.get("system_temp")),
            "uptime_seconds": system.get("uptime_seconds", summary.get("uptime_seconds")),
            "system": safe_json(system), "hardware": safe_json(hardware),
            "storage": safe_json(storage), "network": safe_json(network),
            "collectors": safe_json(summary.get("collectors", {})),
            "metrics": safe_json(summary),
        }


class QnapQtsApiAdapter(Adapter):
    adapter_id = "qnap_qts_api"

    def __init__(self):
        self._sessions: dict[str, str] = {}

    def forget(self, instance_id: str) -> None:
        self._sessions.pop(str(instance_id), None)

    def _login(self, instance: dict[str, Any]) -> str:
        creds = self.creds(instance)
        username = str(creds.get("username", ""))
        password = str(creds.get("password", ""))
        if not username or not password:
            raise IntegrationError("credentials_required", "需要 QNAP 用户名和密码。", 422)
        # QNAP's published QTS Authentication API specifies authLogin.cgi query parameters.
        # The request is HTTPS-only and remme=0 avoids retaining a qtoken.
        query = urllib.parse.urlencode({
            "user": username, "pwd": base64.b64encode(password.encode("utf-8")).decode("ascii"),
            "remme": "0", "serviceKey": "1",
        })
        _, _, raw = request_bytes(join_url(self.base(instance), "/cgi-bin/authLogin.cgi") + "?" + query,
                                  method="GET", headers={"Accept": "application/xml"}, timeout=self.timeout(instance),
                                  verify_tls=self.tls(instance), max_bytes=128_000)
        root = parse_xml(raw.decode("utf-8", errors="replace"))
        passed = root.findtext(".//authPassed")
        sid = root.findtext(".//authSid")
        if root.findtext(".//need_2sv") == "1":
            raise IntegrationError("qnap_2sv_required", "这个 QNAP 账号开启了两步验证，请用专门的 API 账号，或改用 SNMP 集成。", 401)
        if passed not in {"1", "true", "True"} or not sid:
            raise IntegrationError("qnap_authentication_failed", "QNAP 拒绝了这组账号密码。", 401)
        return sid.strip()

    def _session(self, instance: dict[str, Any]) -> str:
        instance_id = str(instance.get("instance_id", ""))
        sid = self._sessions.get(instance_id)
        if sid:
            try:
                status = request_json(self.base(instance), "/cgi-bin/filemanager/utilRequest.cgi",
                                      query={"func": "check_sid", "sid": sid}, timeout=self.timeout(instance),
                                      verify_tls=self.tls(instance))
                if isinstance(status, dict) and str(status.get("status")) == "1":
                    return sid
            except IntegrationError:
                pass
            self._sessions.pop(instance_id, None)
        sid = self._login(instance)
        self._sessions[instance_id] = sid
        return sid

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        base = self.base(instance)
        sid = self._session(instance)
        result: dict[str, Any] = {"health": "ok", "auth_method": "QTS authLogin.cgi SID", "system_settings": {}, "shared_folders": []}
        settings = request_json(base, "/cgi-bin/filemanager/utilRequest.cgi", query={"sid": sid, "func": "get_sys_setting"},
                                timeout=self.timeout(instance), verify_tls=self.tls(instance))
        if not isinstance(settings, dict) or ("status" in settings and str(settings.get("status")) != "1"):
            raise IntegrationError("qnap_invalid_system_response", "QNAP 返回的系统设置格式不对。")
        result["system_settings"] = safe_json(settings)
        result["qts_api_sys_version"] = settings.get("sys_version")
        result["qsync_version"] = settings.get("qsync_version")
        result["qvrpro_flag"] = settings.get("qvrpro")
        result["hbs3_enabled"] = settings.get("hbs_enable")
        result["hbs3_version"] = settings.get("hbs_version")
        result["services"] = {
            "hbs3_enabled": settings.get("hbs_enable"), "hbs3_version": settings.get("hbs_version"),
            "qsync_version": settings.get("qsync_version"), "qvrpro_flag": settings.get("qvrpro"),
            "snapshot_supported": settings.get("snapshot_support"), "cachemount_flag": settings.get("cachemount"),
            "cachemount_status": settings.get("cm_status"), "media_streaming_add_on": settings.get("media_streaming_add_on"),
        }
        names = self.settings(instance).get("shared_folders", [])
        if isinstance(names, str):
            names = [value.strip() for value in names.split(",") if value.strip()]
        if not isinstance(names, list):
            names = []
        if len(names) > 50:
            raise IntegrationError("too_many_shared_folders", "最多查询 50 个共享文件夹。", 422)
        for name in names:
            share_name = str(name).strip()[:128]
            if not share_name:
                continue
            data = request_json(base, "/cgi-bin/filemanager/utilRequest.cgi",
                                query={"sid": sid, "func": "get_shared_folder_info", "name": share_name, "refresh": "0"},
                                timeout=self.timeout(instance), verify_tls=self.tls(instance))
            rows = data.get("datas", []) if isinstance(data, dict) else []
            if isinstance(data, dict) and "status" in data and str(data.get("status")) != "1":
                raise IntegrationError("qnap_storage_query_failed", "QNAP 没有返回共享文件夹的存储信息。")
            for row in rows[:20] if isinstance(rows, list) else []:
                if isinstance(row, dict):
                    result["shared_folders"].append(safe_json(row))
        result["shared_folder_count"] = len(result["shared_folders"])
        result["storage_note"] = "Shared-folder storage data is queried only for names explicitly configured in this integration instance."
        return result


class QnapSnmpAdapter(Adapter):
    adapter_id = "qnap_snmp"

    def _run(self, instance: dict[str, Any], oid: str, walk: bool = False) -> str:
        creds = self.creds(instance)
        settings = self.settings(instance)
        parsed_target = urllib.parse.urlsplit(self.base(instance))
        host = parsed_target.hostname or settings.get("host")
        if not host or not re.fullmatch(r"[A-Za-z0-9_.:%-]{1,253}", str(host)) or str(host).startswith("-"):
            raise IntegrationError("snmp_host_required", "需要有效的 SNMP 主机。", 422)
        port = parsed_target.port or 161
        target = f"udp6:[{host}]:{port}" if ":" in str(host) else f"udp:{host}:{port}"
        version = str(creds.get("snmp_version", "3"))
        config_lines = []
        def conf_quote(value: Any) -> str:
            text = str(value)
            if "\n" in text or "\r" in text or "\x00" in text:
                raise IntegrationError("invalid_snmp_credentials", "SNMP 凭据里有不支持的字符。", 422)
            return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'

        if version == "3":
            username = str(creds.get("username", ""))
            if not username or len(username) > 128 or any(ch.isspace() for ch in username):
                raise IntegrationError("snmp_username_required", "SNMPv3 用户名不能为空，也不能有空格。", 422)
            if creds.get("privacy_password") and not creds.get("auth_password"):
                raise IntegrationError("snmp_auth_required_for_privacy", "SNMPv3 加密需要先开启认证。", 422)
            level = "authPriv" if creds.get("privacy_password") else ("authNoPriv" if creds.get("auth_password") else "noAuthNoPriv")
            auth_protocol = str(creds.get("auth_protocol", "SHA")).upper()
            privacy_protocol = str(creds.get("privacy_protocol", "AES")).upper()
            if level in {"authPriv", "authNoPriv"} and auth_protocol not in {"MD5", "SHA"}:
                raise IntegrationError("unsupported_snmp_auth_protocol", "SNMPv3 认证协议只能是 MD5 或 SHA。", 422)
            if level == "authPriv" and privacy_protocol not in {"DES", "AES"}:
                raise IntegrationError("unsupported_snmp_privacy_protocol", "SNMPv3 加密协议只能是 DES 或 AES。", 422)
            config_lines += ["defVersion 3", f"defSecurityName {conf_quote(username)}", f"defSecurityLevel {level}"]
            if level in {"authPriv", "authNoPriv"}:
                config_lines += [f"defAuthType {auth_protocol}", f"defAuthPassphrase {conf_quote(creds.get('auth_password', ''))}"]
            if level == "authPriv":
                config_lines += [f"defPrivType {privacy_protocol}", f"defPrivPassphrase {conf_quote(creds.get('privacy_password', ''))}"]
        elif version == "2c":
            community = str(creds.get("community", ""))
            if not community or len(community) > 256 or "\n" in community or "\r" in community:
                raise IntegrationError("snmp_community_required", "需要填写 SNMPv2c 团体名。", 422)
            config_lines += ["defVersion 2c", f"defCommunity {conf_quote(community)}"]
        else:
            raise IntegrationError("unsupported_snmp_version", "只支持 SNMPv3 和 SNMPv2c。", 422)
        with tempfile.TemporaryDirectory(prefix="qnap-snmp-") as directory:
            config_path = Path(directory) / "snmp.conf"
            config_path.write_text("\n".join(config_lines) + "\n", encoding="utf-8")
            config_path.chmod(0o600)
            env = os.environ.copy()
            env["SNMPCONFPATH"] = directory
            # -OQ keeps the '=' delimiter; -Ot returns numeric TimeTicks.
            command = ["snmpwalk" if walk else "snmpget", "-On", "-OQ", "-Ot", "-t", str(min(self.timeout(instance), 10)), "-r", "0", target, oid]
            try:
                completed = subprocess.run(command, capture_output=True, text=True, timeout=self.timeout(instance) + 3,
                                           check=False, env=env)
            except FileNotFoundError as exc:
                raise IntegrationError("snmp_client_unavailable", "镜像里没有 Net-SNMP 客户端。") from exc
            except subprocess.TimeoutExpired as exc:
                raise IntegrationError("snmp_timeout", "SNMP 请求超时。") from exc
            if completed.returncode != 0:
                raise IntegrationError("snmp_request_failed", "SNMP 请求失败，请检查主机、版本和凭据。")
            return completed.stdout[:512_000]

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        started = time.monotonic()
        system_oids = {
            "sys_descr": "1.3.6.1.2.1.1.1.0",
            "uptime_ticks": "1.3.6.1.2.1.1.3.0",
            "sys_name": "1.3.6.1.2.1.1.5.0",
        }
        system: dict[str, str] = {}
        for key, oid in system_oids.items():
            raw = self._run(instance, oid, False).strip()
            system[key] = raw.split(" = ", 1)[-1].strip().strip('"')
        qnap_raw = self._run(instance, "1.3.6.1.4.1.24681.2", True)
        rows = []
        for line in qnap_raw.splitlines()[:500]:
            if " = " in line:
                oid, value = line.split(" = ", 1)
                rows.append({"oid": oid.strip(), "value": value.strip()[:500]})
        ticks = system.get("uptime_ticks", "")
        return {"health": "ok", "system": system,
                "sys_name": system.get("sys_name"), "sys_descr": system.get("sys_descr"),
                "uptime_ticks": int(ticks) if ticks.isdigit() else None,
                "qnap_enterprise_oids": rows,
                "qnap_oid_count": len(rows), "snmp_version": self.creds(instance).get("snmp_version", "3"),
                "latency_ms": int((time.monotonic() - started) * 1000)}


def parse_prometheus_metrics(raw: str, limit: int = 300) -> list[dict[str, Any]]:
    result = []
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or " " not in line:
            continue
        metric, value = line.rsplit(" ", 1)
        try:
            number = float(value)
        except ValueError:
            continue
        result.append({"metric": metric[:300], "value": number})
        if len(result) >= limit:
            break
    return result


def _ticks(value: Any) -> int | None:
    return round(value / 10_000_000) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def media_sessions(value: Any) -> list[dict[str, Any]]:
    """Who is watching what, from /Sessions of Emby, Jellyfin and compatible servers."""
    playing = []
    for item in bounded_list(value, 100):
        if not isinstance(item, dict) or not isinstance(item.get("NowPlayingItem"), dict):
            continue
        media = item["NowPlayingItem"]
        state = item.get("PlayState") if isinstance(item.get("PlayState"), dict) else {}
        method = str(state.get("PlayMethod") or "")
        playing.append({
            "user": item.get("UserName"), "device": item.get("DeviceName"), "client": item.get("Client"),
            "item": media.get("Name"), "series": media.get("SeriesName"), "season": media.get("ParentIndexNumber"), "episode": media.get("IndexNumber"),
            "runtime_seconds": _ticks(media.get("RunTimeTicks")), "position_seconds": _ticks(state.get("PositionTicks")), "paused": state.get("IsPaused") is True,
            "transcoding": method == "Transcode" if method else bool(item.get("TranscodingInfo")),
            # An episode's own picture is a still; its series has the poster.
            "image_id": media.get("SeriesId") or media.get("Id"),
        })
    return playing


_EXTRAS: dict[str, tuple[float, dict[str, Any]]] = {}
EXTRAS_SECONDS = 300


def media_extras(base: str, headers: dict[str, str], timeout: float, tls: bool) -> dict[str, Any]:
    """Users, libraries and the newest titles, asked for every five minutes: they change slowly and cost
    the server more than the sessions do. Each is optional: a restricted key still gets the rest."""
    cached = _EXTRAS.get(base)
    if cached and time.monotonic() - cached[0] < EXTRAS_SECONDS:
        return cached[1]
    result: dict[str, Any] = {}

    def ask(path: str, query: dict[str, Any] | None = None) -> Any:
        try:
            return request_json(base, path, headers=headers, timeout=timeout, verify_tls=tls, query=query, max_bytes=4_000_000)
        except IntegrationError:
            return None

    users = ask("/Users")
    if isinstance(users, list):
        result["user_count"] = len(users)
    libraries = ask("/Library/VirtualFolders")
    if isinstance(libraries, dict):
        libraries = libraries.get("Items")
    if isinstance(libraries, list):
        result["library_count"] = len(libraries)
        result["libraries"] = [{"name": item.get("Name"), "type": item.get("CollectionType")} for item in libraries[:50] if isinstance(item, dict)]
    latest = ask("/Items", {"Recursive": "true", "IncludeItemTypes": "Movie,Series", "SortBy": "DateCreated", "SortOrder": "Descending", "Limit": 12,
                            "Fields": "DateCreated,ProductionYear", "ImageTypeLimit": 1, "EnableImageTypes": "Primary"})
    rows = latest.get("Items") if isinstance(latest, dict) else None
    if isinstance(rows, list):
        result["latest"] = [{"id": item.get("Id"), "name": item.get("Name"), "year": item.get("ProductionYear"), "type": item.get("Type"),
                             "has_image": bool((item.get("ImageTags") or {}).get("Primary"))} for item in rows[:12] if isinstance(item, dict)]
    if result:
        _EXTRAS[base] = (time.monotonic(), result)
    return result


class EmbyAdapter(Adapter):
    adapter_id = "emby"
    info_path = "/System/Info"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        key = str(self.creds(instance).get("api_key", ""))
        if not key:
            raise IntegrationError("api_key_required", self._key_message(), 422)
        headers = {"X-Emby-Token": key}
        base, timeout, tls = self.base(instance), self.timeout(instance), self.tls(instance)
        info = request_json(base, self.info_path, headers=headers, timeout=timeout, verify_tls=tls)
        sessions = request_json(base, "/Sessions", headers=headers, timeout=timeout, verify_tls=tls)
        counts = request_json(base, "/Items/Counts", headers=headers, timeout=timeout, verify_tls=tls)
        playing = media_sessions(sessions)
        media_total = sum(value for value in (counts or {}).values() if isinstance(value, (int, float)))
        return {"health": "ok", "version": info.get("Version"), "server_name": info.get("ServerName"),
                "media_total_items": media_total, "media_counts": safe_json(counts), "active_sessions": len(playing),
                "transcoding_sessions": sum(1 for item in playing if item["transcoding"]), "playing": playing,
                **media_extras(base, headers, timeout, tls)}

    def _key_message(self) -> str:
        return "需要 Emby API 密钥。"


class JellyfinAdapter(EmbyAdapter):
    adapter_id = "jellyfin"
    info_path = "/System/Info/Public"

    def _key_message(self) -> str:
        return "需要 Jellyfin API 密钥。"


class AudiobookshelfAdapter(Adapter):
    adapter_id = "audiobookshelf"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        token = str(self.creds(instance).get("token", ""))
        if not token:
            raise IntegrationError("token_required", "需要 Audiobookshelf API 密钥。", 422)
        headers = {"Authorization": "Bearer " + token}
        base = self.base(instance)
        ping = request_json(base, "/ping", timeout=self.timeout(instance), verify_tls=self.tls(instance))
        libraries = request_json(base, "/api/libraries", headers=headers, timeout=self.timeout(instance), verify_tls=self.tls(instance))
        items = libraries.get("libraries", []) if isinstance(libraries, dict) else []
        return {"health": "ok", "ping": safe_json(ping), "library_count": len(items),
                "libraries": [{"id": item.get("id"), "name": item.get("name"), "media_type": item.get("mediaType"),
                               "folder_count": len(item.get("folders", [])) if isinstance(item.get("folders"), list) else 0}
                              for item in items[:100] if isinstance(item, dict)]}


class PlexAdapter(Adapter):
    adapter_id = "plex"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        token = str(self.creds(instance).get("token", ""))
        if not token:
            raise IntegrationError("token_required", "需要 Plex 令牌。", 422)
        headers = {"Accept": "application/xml", "X-Plex-Token": token}
        base = self.base(instance)
        identity = parse_xml(request_text(base, "/identity", headers=headers, timeout=self.timeout(instance), verify_tls=self.tls(instance)))
        sections = parse_xml(request_text(base, "/library/sections", headers=headers, timeout=self.timeout(instance), verify_tls=self.tls(instance)))
        sessions = parse_xml(request_text(base, "/status/sessions", headers=headers, timeout=self.timeout(instance), verify_tls=self.tls(instance)))
        libraries = [{"title": node.attrib.get("title"), "type": node.attrib.get("type"), "key": node.attrib.get("key")} for node in sections.findall("Directory")]
        playing = [{"title": node.attrib.get("title"), "user": (node.find("User").attrib.get("title") if node.find("User") is not None else None),
                    "player": (node.find("Player").attrib.get("title") if node.find("Player") is not None else None)} for node in sessions.findall("Video")]
        return {"health": "ok", "version": identity.attrib.get("version"), "machine_identifier": identity.attrib.get("machineIdentifier"),
                "library_count": len(libraries), "libraries": libraries, "active_sessions": len(playing), "playing": playing}


class QBittorrentAdapter(Adapter):
    adapter_id = "qbittorrent"

    def _call(self, instance: dict[str, Any], path: str, method: str = "GET", data: dict[str, Any] | None = None,
              cookie: str | None = None) -> tuple[str, dict[str, str]]:
        base = self.base(instance)
        headers = {"Accept": "application/json", "Referer": base, "Origin": base}
        if cookie:
            headers["Cookie"] = cookie
        body = urllib.parse.urlencode(data or {}).encode() if data is not None else None
        if body is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        status, response_headers, raw = request_bytes(base + path, method=method, headers=headers, data=body,
                                                      timeout=self.timeout(instance), verify_tls=self.tls(instance), max_bytes=1_000_000)
        return raw.decode("utf-8", errors="replace"), response_headers

    def _login(self, instance: dict[str, Any]) -> str:
        creds = self.creds(instance)
        if not creds.get("username") or not creds.get("password"):
            raise IntegrationError("credentials_required", "需要 qBittorrent 网页界面的用户名和密码。", 422)
        _, headers = self._call(instance, "/api/v2/auth/login", "POST", {"username": creds["username"], "password": creds["password"]})
        cookie = headers.get("Set-Cookie") or headers.get("set-cookie")
        if not cookie:
            raise IntegrationError("authentication_failed", "qBittorrent 没有返回登录会话。", 401)
        return cookie.split(";", 1)[0]

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        cookie = self._login(instance)
        version, _ = self._call(instance, "/api/v2/app/version", cookie=cookie)
        transfer_raw, _ = self._call(instance, "/api/v2/transfer/info", cookie=cookie)
        torrents_raw, _ = self._call(instance, "/api/v2/torrents/info?limit=200", cookie=cookie)
        try:
            transfer = json.loads(transfer_raw or "{}")
            torrents = json.loads(torrents_raw or "[]")
        except json.JSONDecodeError as exc:
            raise IntegrationError("invalid_upstream_json", "qBittorrent 返回的 JSON 不正确。") from exc
        torrents = torrents if isinstance(torrents, list) else []
        return {"health": "ok", "version": version.strip(), "download_speed": transfer.get("dl_info_speed", 0),
                "upload_speed": transfer.get("up_info_speed", 0), "connection_status": transfer.get("connection_status"),
                "torrent_count": len(torrents), "downloading_count": sum(1 for x in torrents if x.get("state") in {"downloading", "metaDL", "queuedDL", "stalledDL"}),
                "seeding_count": sum(1 for x in torrents if x.get("state") in {"uploading", "queuedUP", "stalledUP", "forcedUP"}),
                "errored_count": sum(1 for x in torrents if x.get("state") in {"error", "missingFiles"}),
                "torrents": [{"hash": x.get("hash"), "name": x.get("name"), "state": x.get("state"), "progress": x.get("progress"),
                              "dlspeed": x.get("dlspeed"), "upspeed": x.get("upspeed"), "eta": x.get("eta"),
                              "ratio": x.get("ratio"), "category": x.get("category"), "tags": x.get("tags")} for x in torrents[:200] if isinstance(x, dict)]}

    def action(self, instance: dict[str, Any], action: str, payload: dict[str, Any]) -> dict[str, Any]:
        # qBittorrent 5 renamed pause/resume to stop/start; 4.x only knows the old names.
        allowed = {"pause": ("stop", "pause"), "resume": ("start", "resume"), "recheck": ("recheck",), "delete": ("delete",)}
        if action not in allowed:
            return super().action(instance, action, payload)
        hashes = payload.get("hashes")
        if not isinstance(hashes, list) or not hashes or len(hashes) > 50:
            raise IntegrationError("invalid_hashes", "请提供 1 到 50 个种子哈希。", 422)
        clean = []
        for value in hashes:
            item = str(value).lower()
            if not re.fullmatch(r"[a-f0-9]{40,64}", item):
                raise IntegrationError("invalid_hash", "种子哈希的格式不正确。", 422)
            clean.append(item)
        cookie = self._login(instance)
        form = {"hashes": "|".join(clean)}
        if action == "delete":
            form["deleteFiles"] = "true" if payload.get("delete_files") is True else "false"
        for index, endpoint in enumerate(allowed[action]):
            try:
                self._call(instance, "/api/v2/torrents/" + endpoint, "POST", form, cookie)
                break
            except IntegrationError as exc:
                if exc.code != "upstream_http_error" or index == len(allowed[action]) - 1:
                    raise
        return {"ok": True, "action": action, "affected": len(clean), "files_deleted": form.get("deleteFiles") == "true"}


class TransmissionAdapter(Adapter):
    adapter_id = "transmission"

    def _rpc(self, instance: dict[str, Any], method: str, arguments: dict[str, Any] | None = None) -> Any:
        creds = self.creds(instance)
        headers = {"Content-Type": "application/json"}
        if creds.get("username") is not None:
            headers["Authorization"] = basic_auth(str(creds.get("username", "")), str(creds.get("password", "")))
        session_id = None
        body = json.dumps({"method": method, "arguments": arguments or {}}, separators=(",", ":")).encode()
        for _ in range(2):
            if session_id:
                headers["X-Transmission-Session-Id"] = session_id
            status, response_headers, raw = request_bytes(
                self.base(instance) + "/transmission/rpc", method="POST", headers=headers, data=body,
                timeout=self.timeout(instance), verify_tls=self.tls(instance), max_bytes=1_000_000,
                accepted_statuses={409},
            )
            if status == 409:
                session_id = response_headers.get("X-Transmission-Session-Id") or response_headers.get("x-transmission-session-id")
                if not session_id:
                    raise IntegrationError("transmission_session_failed", "Transmission 没有返回会话标识。")
                continue
            try:
                response = json.loads(raw.decode() or "{}")
            except json.JSONDecodeError as exc:
                raise IntegrationError("invalid_upstream_json", "Transmission 返回的 JSON 不正确。") from exc
            if response.get("result") != "success":
                raise IntegrationError("transmission_rpc_error", "Transmission RPC 返回了错误。")
            return response.get("arguments", {})
        raise IntegrationError("transmission_session_failed", "Transmission RPC 会话协商失败。")

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        stats = self._rpc(instance, "session-stats")
        torrents = self._rpc(instance, "torrent-get", {"fields": ["id", "name", "status", "percentDone", "rateDownload", "rateUpload", "eta", "uploadedEver", "downloadedEver"]}).get("torrents", [])
        return {"health": "ok", "download_speed": stats.get("downloadSpeed", 0), "upload_speed": stats.get("uploadSpeed", 0),
                "torrent_count": len(torrents), "active_torrent_count": stats.get("activeTorrentCount", 0),
                "paused_torrent_count": stats.get("pausedTorrentCount", 0), "torrents": safe_json(torrents[:200])}

    def action(self, instance: dict[str, Any], action: str, payload: dict[str, Any]) -> dict[str, Any]:
        methods = {"pause": "torrent-stop", "resume": "torrent-start", "verify": "torrent-verify", "delete": "torrent-remove"}
        if action not in methods:
            return super().action(instance, action, payload)
        ids = payload.get("ids")
        if not isinstance(ids, list) or not ids or len(ids) > 50 or any(not isinstance(x, int) or isinstance(x, bool) or x < 1 for x in ids):
            raise IntegrationError("invalid_torrent_ids", "请提供 1 到 50 个正整数种子 ID。", 422)
        arguments: dict[str, Any] = {"ids": ids}
        if action == "delete":
            arguments["delete-local-data"] = payload.get("delete_files") is True
        self._rpc(instance, methods[action], arguments)
        return {"ok": True, "action": action, "affected": len(ids), "files_deleted": arguments.get("delete-local-data", False)}


class MoviePilotV3Adapter(Adapter):
    """MoviePilot V2 and V3: both serve /api/v1 and accept the API token as X-API-KEY."""
    adapter_id = "moviepilot_v3"
    # Versions that keep the dashboard for signed-in users offer the same answers under "…2?token=".
    ENDPOINTS = {
        "system": ("/api/v1/dashboard/system",), "statistics": ("/api/v1/dashboard/statistic", "/api/v1/dashboard/statistic2"),
        "storage": ("/api/v1/dashboard/storage", "/api/v1/dashboard/storage2"), "downloader": ("/api/v1/dashboard/downloader", "/api/v1/dashboard/downloader2"),
        "schedule": ("/api/v1/dashboard/schedule", "/api/v1/dashboard/schedule2"), "downloads": ("/api/v1/download/",),
        "subscriptions": ("/api/v1/subscribe/", "/api/v1/subscribe/list"), "transfer_history": ("/api/v1/history/transfer?page=1&count=5",),
        "transfer_queue": ("/api/v1/transfer/queue",),
    }
    # Missing on some versions; the card does without them.
    OPTIONAL = {"system", "schedule", "transfer_queue"}

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        key = str(self.creds(instance).get("api_key", ""))
        if not key:
            raise IntegrationError("api_key_required", "需要 MoviePilot 的 API 密钥。", 422)
        headers = {"X-API-KEY": key}
        base, timeout, tls = self.base(instance), self.timeout(instance), self.tls(instance)
        ping_raw = request_text(base, "/api/v1/system/ping", headers=headers, timeout=timeout, verify_tls=tls, max_bytes=64_000)
        try:
            ping_value = json.loads(ping_raw)
        except json.JSONDecodeError:
            ping_value = ping_raw.strip()[:500]
        result: dict[str, Any] = {"health": "ok", "ping": safe_json(ping_value), "api_version": "/api/v1"}
        errors = {}
        for name, paths in self.ENDPOINTS.items():
            for index, path in enumerate(paths):
                try:
                    value = request_json(base, path, headers=headers, timeout=timeout, verify_tls=tls,
                                         query={"token": key} if index else None, max_bytes=4_000_000)
                    result[name] = safe_json(value)
                    errors.pop(name, None)
                    break
                except IntegrationError as exc:
                    errors[name] = exc.code
        result["partial_errors"] = {name: code for name, code in errors.items() if name not in self.OPTIONAL}
        result.update(self._figures(result))
        return result

    @staticmethod
    def _figures(result: dict[str, Any]) -> dict[str, Any]:
        # One media server answers with an object, several with a list of them.
        servers = result.get("statistics")
        servers = [item for item in (servers if isinstance(servers, list) else [servers]) if isinstance(item, dict)]
        figures: dict[str, Any] = {}
        for name in ("movie_count", "tv_count", "episode_count", "user_count"):
            values = [item[name] for item in servers if isinstance(item.get(name), (int, float))]
            if values:
                figures[name] = sum(values)
        for name, source in (("download_count", "downloads"), ("subscribe_count", "subscriptions"), ("transfer_queue_count", "transfer_queue")):
            if isinstance(result.get(source), list):
                figures[name] = len(result[source])
        downloader = result.get("downloader")
        if isinstance(downloader, dict):
            for name in ("download_speed", "upload_speed"):
                if isinstance(downloader.get(name), (int, float)):
                    figures[name] = downloader[name]
        return figures


class ServarrAdapter(Adapter):
    adapter_id = "servarr"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        provider = instance["provider_id"]
        key = str(self.creds(instance).get("api_key", ""))
        if not key:
            raise IntegrationError("api_key_required", "需要 Servarr API 密钥。", 422)
        version = "v1" if provider in {"prowlarr", "lidarr", "readarr"} else "v3"
        headers = {"X-Api-Key": key}
        base = self.base(instance)
        status = request_json(base, f"/api/{version}/system/status", headers=headers, timeout=self.timeout(instance), verify_tls=self.tls(instance))
        result: dict[str, Any] = {"health": "ok", "version": status.get("version"), "instance_name": status.get("instanceName"),
                                  "branch": status.get("branch"), "is_debug": status.get("isDebug")}
        try:
            queue = request_json(base, f"/api/{version}/queue?page=1&pageSize=50", headers=headers,
                                 timeout=self.timeout(instance), verify_tls=self.tls(instance))
            result["queue"] = safe_json(queue)
        except IntegrationError as exc:
            result["queue_error"] = exc.code
        if provider == "radarr":
            path = "/api/v3/movie"
        elif provider == "sonarr":
            path = "/api/v3/series"
        elif provider == "lidarr":
            path = "/api/v1/artist"
        elif provider == "readarr":
            path = "/api/v1/author"
        else:
            path = "/api/v1/indexer"
        try:
            library = request_json(base, path, headers=headers, timeout=self.timeout(instance), verify_tls=self.tls(instance))
            result["library_count"] = len(library) if isinstance(library, list) else None
            result["library_preview"] = safe_json(library[:30] if isinstance(library, list) else library)
        except IntegrationError as exc:
            result["library_error"] = exc.code
        return result


class ImmichAdapter(Adapter):
    adapter_id = "immich"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        key = str(self.creds(instance).get("api_key", ""))
        if not key:
            raise IntegrationError("api_key_required", "需要 Immich API 密钥。", 422)
        headers = {"x-api-key": key}
        base = self.base(instance)
        info = request_json(base, "/api/server-info", headers=headers, timeout=self.timeout(instance), verify_tls=self.tls(instance))
        stats = request_json(base, "/api/server-statistics", headers=headers, timeout=self.timeout(instance), verify_tls=self.tls(instance))
        return {"health": "ok", "version": info.get("version"), "server_info": safe_json(info), "statistics": safe_json(stats)}


class SyncthingAdapter(Adapter):
    adapter_id = "syncthing"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        key = str(self.creds(instance).get("api_key", ""))
        if not key:
            raise IntegrationError("api_key_required", "需要 Syncthing API 密钥。", 422)
        headers = {"X-API-Key": key}
        base = self.base(instance)
        status = request_json(base, "/rest/system/status", headers=headers, timeout=self.timeout(instance), verify_tls=self.tls(instance))
        connections = request_json(base, "/rest/system/connections", headers=headers, timeout=self.timeout(instance), verify_tls=self.tls(instance))
        devices = connections.get("connections", {}) if isinstance(connections, dict) else {}
        folders = request_json(base, "/rest/stats/folder", headers=headers, timeout=self.timeout(instance), verify_tls=self.tls(instance))
        return {"health": "ok", "version": status.get("version"), "uptime": status.get("uptime"),
                "device_count": len(devices), "connected_device_count": sum(1 for x in devices.values() if x.get("connected")),
                "devices": safe_json(devices), "folders": safe_json(folders)}


class NextcloudAdapter(Adapter):
    adapter_id = "nextcloud"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        creds = self.creds(instance)
        if not creds.get("username") or not creds.get("password"):
            raise IntegrationError("credentials_required", "需要 Nextcloud 用户名和应用密码。", 422)
        headers = {"Authorization": basic_auth(str(creds["username"]), str(creds["password"])), "OCS-APIRequest": "true", "Accept": "application/json"}
        info = request_json(self.base(instance), "/ocs/v2.php/apps/serverinfo/api/v1/info?format=json", headers=headers,
                            timeout=self.timeout(instance), verify_tls=self.tls(instance))
        data = ((info.get("ocs") or {}).get("data") or {}) if isinstance(info, dict) else {}
        return {"health": "ok", "server_info": safe_json(data)}


class AdGuardAdapter(Adapter):
    adapter_id = "adguard"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        creds = self.creds(instance)
        headers = {}
        if creds.get("username") is not None:
            headers["Authorization"] = basic_auth(str(creds.get("username", "")), str(creds.get("password", "")))
        base = self.base(instance)
        status = request_json(base, "/control/status", headers=headers, timeout=self.timeout(instance), verify_tls=self.tls(instance))
        result = {"health": "ok", "status": safe_json(status)}
        try:
            result["statistics"] = safe_json(request_json(base, "/control/stats", headers=headers, timeout=self.timeout(instance), verify_tls=self.tls(instance)))
        except IntegrationError as exc:
            result["statistics_error"] = exc.code
        return result


class HomeAssistantAdapter(Adapter):
    adapter_id = "home_assistant"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        token = str(self.creds(instance).get("token", ""))
        if not token:
            raise IntegrationError("token_required", "需要 Home Assistant 长期访问令牌。", 422)
        headers = {"Authorization": "Bearer " + token}
        base = self.base(instance)
        version = request_json(base, "/api/", headers=headers, timeout=self.timeout(instance), verify_tls=self.tls(instance))
        states = request_json(base, "/api/states", headers=headers, timeout=self.timeout(instance), verify_tls=self.tls(instance), max_bytes=2_000_000)
        entities = states if isinstance(states, list) else []
        domains: dict[str, int] = {}
        for item in entities:
            entity_id = str(item.get("entity_id", ""))
            domain = entity_id.split(".", 1)[0] if "." in entity_id else "unknown"
            domains[domain] = domains.get(domain, 0) + 1
        return {"health": "ok", "message": version.get("message") if isinstance(version, dict) else "ok",
                "entity_count": len(entities), "domains": domains}


class FrigateAdapter(Adapter):
    adapter_id = "frigate"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        base = self.base(instance)
        version = request_json(base, "/api/version", timeout=self.timeout(instance), verify_tls=self.tls(instance))
        stats = request_json(base, "/api/stats", timeout=self.timeout(instance), verify_tls=self.tls(instance))
        cameras = stats.get("cameras", {}) if isinstance(stats, dict) else {}
        return {"health": "ok", "version": version, "camera_count": len(cameras), "cameras": safe_json(cameras), "stats": safe_json(stats)}


class PortainerAdapter(Adapter):
    adapter_id = "portainer"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        key = str(self.creds(instance).get("api_key", ""))
        headers = {"X-API-Key": key} if key else {}
        base = self.base(instance)
        status = request_json(base, "/api/status", headers=headers, timeout=self.timeout(instance), verify_tls=self.tls(instance))
        result = {"health": "ok", "version": status.get("Version"), "status": safe_json(status)}
        if key:
            try:
                endpoints = request_json(base, "/api/endpoints", headers=headers, timeout=self.timeout(instance), verify_tls=self.tls(instance))
                result["endpoint_count"] = len(endpoints) if isinstance(endpoints, list) else None
                result["endpoints"] = safe_json(endpoints)
            except IntegrationError as exc:
                result["endpoints_error"] = exc.code
        return result


class OllamaAdapter(Adapter):
    adapter_id = "ollama"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        base = self.base(instance)
        version = request_json(base, "/api/version", timeout=self.timeout(instance), verify_tls=self.tls(instance))
        tags = request_json(base, "/api/tags", timeout=self.timeout(instance), verify_tls=self.tls(instance))
        running = request_json(base, "/api/ps", timeout=self.timeout(instance), verify_tls=self.tls(instance))
        models = tags.get("models", []) if isinstance(tags, dict) else []
        active = running.get("models", []) if isinstance(running, dict) else []
        return {"health": "ok", "version": version.get("version"), "model_count": len(models),
                "models": safe_json(models), "running_model_count": len(active), "running_models": safe_json(active)}


class GiteaAdapter(Adapter):
    adapter_id = "gitea"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        token = str(self.creds(instance).get("token", ""))
        headers = {"Authorization": "token " + token} if token else {}
        version = request_json(self.base(instance), "/api/v1/version", headers=headers, timeout=self.timeout(instance), verify_tls=self.tls(instance))
        return {"health": "ok", "version": version.get("version") if isinstance(version, dict) else version}


class N8nAdapter(Adapter):
    adapter_id = "n8n"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        key = str(self.creds(instance).get("api_key", ""))
        if not key:
            raise IntegrationError("api_key_required", "需要 n8n API 密钥。", 422)
        headers = {"X-N8N-API-KEY": key}
        data = request_json(self.base(instance), "/api/v1/workflows?limit=100", headers=headers,
                            timeout=self.timeout(instance), verify_tls=self.tls(instance))
        items = data.get("data", []) if isinstance(data, dict) else []
        return {"health": "ok", "workflow_count": data.get("count", len(items)) if isinstance(data, dict) else len(items),
                "workflows": [{"id": x.get("id"), "name": x.get("name"), "active": x.get("active")} for x in items[:100] if isinstance(x, dict)]}


class NzbgetAdapter(Adapter):
    adapter_id = "nzbget"

    def _rpc(self, instance: dict[str, Any], method: str, params: list[Any] | None = None) -> Any:
        creds = self.creds(instance)
        if not creds.get("username") or not creds.get("password"):
            raise IntegrationError("credentials_required", "需要 NZBGet RPC 用户名和密码。", 422)
        headers = {"Authorization": basic_auth(str(creds["username"]), str(creds["password"]))}
        response = request_json(self.base(instance), "/jsonrpc", method="POST", headers=headers,
                                data={"method": method, "params": params or [], "id": "qnap-monitoring"},
                                timeout=self.timeout(instance), verify_tls=self.tls(instance))
        if not isinstance(response, dict) or response.get("error"):
            raise IntegrationError("nzbget_rpc_error", "NZBGet JSON-RPC 返回了错误。")
        return response.get("result")

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        status = self._rpc(instance, "status") or {}
        groups = self._rpc(instance, "listgroups") or []
        return {"health": "ok", "download_rate": status.get("DownloadRate"),
                "remaining_size_mb": status.get("RemainingSizeMB"), "download_paused": status.get("DownloadPaused"),
                "queue_count": len(groups) if isinstance(groups, list) else 0,
                "queue": [{"id": item.get("NZBID"), "name": item.get("NZBName"), "status": item.get("Status"),
                           "remaining_size_mb": item.get("RemainingSizeMB"), "download_rate": item.get("DownloadRate")}
                          for item in groups[:100] if isinstance(item, dict)]}


class PaperlessAdapter(Adapter):
    adapter_id = "paperless"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        token = str(self.creds(instance).get("token", ""))
        if not token:
            raise IntegrationError("token_required", "需要 Paperless-ngx API 令牌。", 422)
        headers = {"Authorization": "Token " + token}
        base = self.base(instance)
        documents = request_json(base, "/api/documents/?page_size=1", headers=headers,
                                 timeout=self.timeout(instance), verify_tls=self.tls(instance))
        return {"health": "ok", "document_count": documents.get("count") if isinstance(documents, dict) else None,
                "sample": safe_json((documents.get("results") or [])[:1]) if isinstance(documents, dict) else []}


class SABnzbdAdapter(Adapter):
    adapter_id = "sabnzbd"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        key = str(self.creds(instance).get("api_key", ""))
        if not key:
            raise IntegrationError("api_key_required", "需要 SABnzbd API 密钥。", 422)
        queue = request_json(self.base(instance), "/api", query={"mode": "queue", "output": "json", "apikey": key},
                             timeout=self.timeout(instance), verify_tls=self.tls(instance))
        data = (queue.get("queue") or {}) if isinstance(queue, dict) else {}
        slots = data.get("slots", []) if isinstance(data, dict) else []
        return {"health": "ok", "status": data.get("status"), "speed": data.get("kbpersec"), "queue_count": len(slots),
                "queue": [{"filename": x.get("filename"), "status": x.get("status"), "percentage": x.get("percentage"),
                           "timeleft": x.get("timeleft")} for x in slots[:100] if isinstance(x, dict)]}


class JellyseerrAdapter(Adapter):
    adapter_id = "jellyseerr"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        key = str(self.creds(instance).get("api_key", ""))
        if not key:
            raise IntegrationError("api_key_required", "需要 Jellyseerr/Overseerr API 密钥。", 422)
        headers = {"X-Api-Key": key}
        base = self.base(instance)
        status = request_json(base, "/api/v1/status", headers=headers, timeout=self.timeout(instance), verify_tls=self.tls(instance))
        result = {"health": "ok", "version": status.get("version"), "status": safe_json(status)}
        try:
            result["request_count"] = safe_json(request_json(base, "/api/v1/request/count", headers=headers,
                                                               timeout=self.timeout(instance), verify_tls=self.tls(instance)))
        except IntegrationError as exc:
            result["request_count_error"] = exc.code
        return result


class MinioAdapter(Adapter):
    adapter_id = "minio"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        path = str(self.settings(instance).get("metrics_path") or "/minio/v2/metrics/cluster")
        raw = request_text(self.base(instance), path, timeout=self.timeout(instance), verify_tls=self.tls(instance), max_bytes=1_000_000)
        return {"health": "ok", "metrics": parse_prometheus_metrics(raw, 500)}


class EmbyCompatibleAdapter(Adapter):
    """Servers that speak Emby's API (NextEmby, NovaEmby): what that API offers,
    without each product's own figures, which have no public interface."""
    adapter_id = "emby_compatible"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        key = str(self.creds(instance).get("api_key", "") or self.creds(instance).get("token", ""))
        headers = {"X-Emby-Token": key} if key else {}
        base, timeout, tls = self.base(instance), self.timeout(instance), self.tls(instance)
        try:
            info = request_json(base, "/System/Info", headers=headers, timeout=timeout, verify_tls=tls) if key else None
        except IntegrationError as exc:
            if exc.code != "upstream_http_error":
                raise
            info = None
        authorised = info is not None
        if info is None:
            info = request_json(base, "/System/Info/Public", timeout=timeout, verify_tls=tls)
        result = {"health": "ok", "version": info.get("Version") if isinstance(info, dict) else None,
                  "server_name": info.get("ServerName") if isinstance(info, dict) else None, "api_key_accepted": authorised}
        if not authorised:
            return result
        for path, name in (("/Sessions", "sessions"), ("/Items/Counts", "counts")):
            try:
                value = request_json(base, path, headers=headers, timeout=timeout, verify_tls=tls)
            except IntegrationError as exc:
                if exc.code != "upstream_http_error":
                    raise
                continue
            if name == "sessions":
                sessions = [item for item in bounded_list(value, 100) if isinstance(item, dict)]
                playing = media_sessions(sessions)
                result.update(active_sessions=len(playing), playing=playing, session_count=len(sessions))
            elif isinstance(value, dict):
                result["media_total_items"] = sum(item for item in value.values() if isinstance(item, (int, float)))
                result["media_counts"] = safe_json(value)
        return {**result, **media_extras(base, headers, timeout, tls)}


def grpc_web_frame(message: bytes = b"") -> bytes:
    return b"\x00" + len(message).to_bytes(4, "big") + message


def grpc_web_unframe(raw: bytes) -> tuple[bytes, dict[str, str]]:
    """The first data frame and the trailers of a gRPC-web response."""
    data, trailers, position = b"", {}, 0
    while position + 5 <= len(raw):
        flag, length = raw[position], int.from_bytes(raw[position + 1:position + 5], "big")
        chunk = raw[position + 5:position + 5 + length]
        position += 5 + length
        if flag & 0x80:
            for line in chunk.decode("utf-8", "replace").split("\r\n"):
                name, _, value = line.partition(":")
                if name:
                    trailers[name.strip().lower()] = value.strip()
        elif not data:
            data = chunk
    return data, trailers


def protobuf_fields(raw: bytes) -> dict[int, list[Any]]:
    """A schema-less protobuf read: field number -> values (ints or bytes)."""
    fields: dict[int, list[Any]] = {}
    position = 0

    def varint() -> int:
        nonlocal position
        shift = value = 0
        while position < len(raw):
            byte = raw[position]
            position += 1
            value |= (byte & 0x7F) << shift
            if not byte & 0x80:
                return value
            shift += 7
            if shift > 63:
                break
        raise IntegrationError("invalid_upstream_protobuf", "服务返回的 protobuf 消息不正确。")

    while position < len(raw):
        key = varint()
        number, wire = key >> 3, key & 7
        if wire == 0:
            value: Any = varint()
        elif wire == 2:
            length = varint()
            value = raw[position:position + length]
            position += length
        elif wire == 1:
            value, position = int.from_bytes(raw[position:position + 8], "little"), position + 8
        elif wire == 5:
            value, position = int.from_bytes(raw[position:position + 4], "little"), position + 4
        else:
            raise IntegrationError("invalid_upstream_protobuf", "服务返回的 protobuf 消息不正确。")
        fields.setdefault(number, []).append(value)
    return fields


class CloudDrive2Adapter(Adapter):
    """CloudDrive2 over gRPC-web with an API token (Settings → API tokens).
    GetAllTasksCount: downloadCount=1, uploadCount=2, clouddriveVersion=3, hasUpdate=5, copyTaskCount=6."""
    adapter_id = "clouddrive2"
    SERVICE = "/clouddrive.CloudDriveFileSrv/"

    def _call(self, instance: dict[str, Any], method: str) -> dict[int, list[Any]]:
        token = str(self.creds(instance).get("token", "") or self.creds(instance).get("api_key", ""))
        if not token:
            raise IntegrationError("token_required", "需要 CloudDrive2 API 令牌。", 422)
        headers = {"Content-Type": "application/grpc-web+proto", "Accept": "application/grpc-web+proto",
                   "X-Grpc-Web": "1", "Authorization": "Bearer " + token}
        status, response_headers, raw = request_bytes(self.base(instance) + self.SERVICE + method, method="POST", headers=headers,
                                                      data=grpc_web_frame(), timeout=self.timeout(instance),
                                                      verify_tls=self.tls(instance), max_bytes=500_000)
        data, trailers = grpc_web_unframe(raw)
        grpc_status = trailers.get("grpc-status") or {key.lower(): value for key, value in response_headers.items()}.get("grpc-status", "0")
        if grpc_status == "16":
            raise IntegrationError("authentication_failed", "CloudDrive2 不接受这个 API 令牌。", 401)
        if grpc_status not in ("0", ""):
            raise IntegrationError("upstream_rpc_error", "CloudDrive2 返回了错误。")
        return protobuf_fields(data)

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        fields = self._call(instance, "GetAllTasksCount")

        def number(index: int) -> int:
            values = fields.get(index) or [0]
            return int(values[0]) if isinstance(values[0], int) else 0

        version = (fields.get(3) or [b""])[0]
        return {"health": "ok", "version": version.decode("utf-8", "replace") if isinstance(version, bytes) else None,
                "download_count": number(1), "upload_count": number(2), "copy_task_count": number(6),
                "has_update": bool(number(5))}


class NezhaAdapter(Adapter):
    """Nezha monitoring: V1 (personal access token or user and password) and the V0 API token."""
    adapter_id = "nezha"

    def _v1_token(self, instance: dict[str, Any]) -> str | None:
        creds = self.creds(instance)
        token = str(creds.get("token", "") or creds.get("api_key", ""))
        if token:
            return token
        if creds.get("username") and creds.get("password"):
            data = request_json(self.base(instance), "/api/v1/login", method="POST",
                                data={"username": creds["username"], "password": creds["password"]},
                                timeout=self.timeout(instance), verify_tls=self.tls(instance))
            token = ((data or {}).get("data") or {}).get("token") if isinstance(data, dict) else None
            if not token:
                raise IntegrationError("authentication_failed", "哪吒拒绝了这组用户名和密码。", 401)
            return str(token)
        return None

    @staticmethod
    def _percent(used: Any, total: Any) -> float | None:
        try:
            return round(float(used) / float(total) * 100, 1) if total else None
        except (TypeError, ValueError):
            return None

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        creds = self.creds(instance)
        base, timeout, tls = self.base(instance), self.timeout(instance), self.tls(instance)
        servers: list[dict[str, Any]] = []
        api = "v1"
        token = self._v1_token(instance)
        if not token:
            raise IntegrationError("credentials_required", "需要哪吒令牌，或者用户名和密码。", 422)
        try:
            data = request_json(base, "/api/v1/server", headers={"Authorization": "Bearer " + token}, timeout=timeout, verify_tls=tls)
            items = (data or {}).get("data") if isinstance(data, dict) else None
            if isinstance(items, dict):
                items = items.get("value")
            if not isinstance(data, dict) or data.get("success") is False or not isinstance(items, list):
                raise IntegrationError("upstream_http_error", "不是 V1 接口。")
            now = time.time()
            for item in items[:300]:
                if not isinstance(item, dict):
                    continue
                host, state = item.get("host") or {}, item.get("state") or {}
                last = item.get("last_active")
                seen = _parse_time(last)
                servers.append({"name": item.get("name"), "online": bool(seen and now - seen < 120),
                                "cpu": state.get("cpu"), "memory_percent": self._percent(state.get("mem_used"), host.get("mem_total")),
                                "disk_percent": self._percent(state.get("disk_used"), host.get("disk_total")),
                                "net_in_speed": state.get("net_in_speed"), "net_out_speed": state.get("net_out_speed"),
                                "uptime": state.get("uptime")})
        except IntegrationError as exc:
            if exc.code != "upstream_http_error" or creds.get("username"):
                raise
            api = "v0"
            data = request_json(base, "/api/v1/server/details", headers={"Authorization": token}, timeout=timeout, verify_tls=tls)
            if not isinstance(data, dict) or data.get("code") not in (0, None) or not isinstance(data.get("result"), list):
                raise IntegrationError("authentication_failed", "哪吒不接受这个令牌。", 401)
            now = time.time()
            for item in data["result"][:300]:
                if not isinstance(item, dict):
                    continue
                host, status = item.get("host") or {}, item.get("status") or {}
                last = item.get("last_active")
                servers.append({"name": item.get("name"), "online": isinstance(last, (int, float)) and last > 0 and now - last < 120,
                                "cpu": status.get("CPU"), "memory_percent": self._percent(status.get("MemUsed"), host.get("MemTotal")),
                                "disk_percent": self._percent(status.get("DiskUsed"), host.get("DiskTotal")),
                                "net_in_speed": status.get("NetInSpeed"), "net_out_speed": status.get("NetOutSpeed"),
                                "uptime": status.get("Uptime")})
        online = [item for item in servers if item["online"]]
        cpus = [float(item["cpu"]) for item in online if isinstance(item.get("cpu"), (int, float))]
        return {"health": "ok", "api_version": api, "server_count": len(servers), "online_count": len(online),
                "offline_count": len(servers) - len(online),
                "average_cpu": round(sum(cpus) / len(cpus), 1) if cpus else None,
                "net_in_speed": sum(item.get("net_in_speed") or 0 for item in online if isinstance(item.get("net_in_speed"), (int, float))),
                "net_out_speed": sum(item.get("net_out_speed") or 0 for item in online if isinstance(item.get("net_out_speed"), (int, float))),
                "servers": servers[:100]}


def _parse_time(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return float(value) if value > 0 else None
    if isinstance(value, str) and value:
        from datetime import datetime
        text = value.strip()
        match = re.match(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.\d+)?(Z|[+-]\d\d:\d\d)?$", text)
        if match:
            try:
                return datetime.fromisoformat(match.group(1) + (match.group(2) or "+00:00").replace("Z", "+00:00")).timestamp()
            except ValueError:
                return None
    return None


class OpenListAdapter(Adapter):
    """OpenList (and AList v3): version, and the state of each storage for an admin token."""
    adapter_id = "openlist"

    def _token(self, instance: dict[str, Any]) -> str | None:
        creds = self.creds(instance)
        token = str(creds.get("token", "") or creds.get("api_key", ""))
        if token:
            return token
        if creds.get("username") and creds.get("password"):
            data = request_json(self.base(instance), "/api/auth/login", method="POST",
                                data={"username": creds["username"], "password": creds["password"]},
                                timeout=self.timeout(instance), verify_tls=self.tls(instance))
            token = ((data or {}).get("data") or {}).get("token") if isinstance(data, dict) and data.get("code") == 200 else None
            if not token:
                raise IntegrationError("authentication_failed", "OpenList 拒绝了这组用户名和密码。", 401)
            return str(token)
        return None

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        base, timeout, tls = self.base(instance), self.timeout(instance), self.tls(instance)
        public = request_json(base, "/api/public/settings", timeout=timeout, verify_tls=tls)
        settings = (public or {}).get("data") if isinstance(public, dict) else None
        settings = settings if isinstance(settings, dict) else {}
        result: dict[str, Any] = {"health": "ok", "version": settings.get("version"), "site_title": settings.get("site_title")}
        token = self._token(instance)
        if not token:
            return result
        data = request_json(base, "/api/admin/storage/list", headers={"Authorization": token}, timeout=timeout, verify_tls=tls,
                            query={"page": 1, "per_page": 500})
        if not isinstance(data, dict) or data.get("code") != 200:
            raise IntegrationError("authentication_failed", "OpenList 不接受这个令牌（需要管理员令牌）。", 401)
        content = ((data.get("data") or {}).get("content") or []) if isinstance(data.get("data"), dict) else []
        storages = [{"mount_path": item.get("mount_path"), "driver": item.get("driver"), "status": item.get("status"),
                     "disabled": bool(item.get("disabled"))} for item in content[:500] if isinstance(item, dict)]
        broken = [item for item in storages if not item["disabled"] and str(item.get("status") or "").lower() not in {"work", "working", ""}]
        result.update(storage_count=len(storages), storage_error_count=len(broken),
                      storage_disabled_count=sum(1 for item in storages if item["disabled"]), storages=storages[:100])
        return result


class SynologyDsmAdapter(Adapter):
    """Synology DSM Web API: system, utilisation and volumes. Accounts with two-step verification cannot sign in."""
    adapter_id = "synology_dsm"
    ERRORS = {400: "authentication_failed", 401: "authentication_failed", 402: "authentication_failed",
              403: "two_factor_required", 404: "two_factor_required", 406: "two_factor_required", 407: "ip_blocked"}

    def _get(self, instance: dict[str, Any], query: dict[str, Any]) -> dict[str, Any]:
        data = request_json(self.base(instance), "/webapi/entry.cgi", query=query, timeout=self.timeout(instance),
                            verify_tls=self.tls(instance))
        if not isinstance(data, dict) or not data.get("success"):
            code = ((data or {}).get("error") or {}).get("code") if isinstance(data, dict) else None
            raise IntegrationError(self.ERRORS.get(code, "upstream_api_error"), f"Synology API error {code}", 401 if code in self.ERRORS else 502)
        return data.get("data") or {}

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        creds = self.creds(instance)
        if not creds.get("username") or not creds.get("password"):
            raise IntegrationError("credentials_required", "需要 DSM 用户名和密码。", 422)
        login = self._get(instance, {"api": "SYNO.API.Auth", "version": 6, "method": "login", "account": creds["username"],
                                     "passwd": creds["password"], "session": "QNAPMonitoring", "format": "sid"})
        sid = login.get("sid")
        if not sid:
            raise IntegrationError("authentication_failed", "DSM 没有返回登录会话。", 401)
        try:
            info = self._get(instance, {"api": "SYNO.Core.System", "version": 1, "method": "info", "_sid": sid})
            usage = self._get(instance, {"api": "SYNO.Core.System.Utilization", "version": 1, "method": "get", "_sid": sid})
            try:
                storage = self._get(instance, {"api": "SYNO.Storage.CGI.Storage", "version": 1, "method": "load_info", "_sid": sid})
            except IntegrationError:
                storage = {}
        finally:
            try:
                self._get(instance, {"api": "SYNO.API.Auth", "version": 6, "method": "logout", "session": "QNAPMonitoring", "_sid": sid})
            except IntegrationError:
                pass
        cpu = usage.get("cpu") or {}
        memory = usage.get("memory") or {}
        network = next((item for item in usage.get("network") or [] if isinstance(item, dict) and item.get("device") == "total"), {})
        volumes = []
        for volume in storage.get("volumes") or []:
            if not isinstance(volume, dict):
                continue
            size = volume.get("size") or {}
            try:
                total, used = int(size.get("total")), int(size.get("used"))
            except (TypeError, ValueError):
                total = used = 0
            volumes.append({"id": volume.get("id") or volume.get("vol_path"), "status": volume.get("status"),
                            "total": total, "used": used, "used_percent": round(used / total * 100, 1) if total else None})
        total = sum(item["total"] for item in volumes)
        used = sum(item["used"] for item in volumes)
        load = [cpu.get(key) for key in ("user_load", "system_load", "other_load") if isinstance(cpu.get(key), (int, float))]
        return {"health": "ok", "model": info.get("model"), "firmware": info.get("firmware_ver"),
                "system_temperature": info.get("sys_temp"), "uptime": info.get("up_time"),
                "cpu_percent": sum(load) if load else None, "memory_percent": memory.get("real_usage"),
                "download_speed": network.get("rx"), "upload_speed": network.get("tx"),
                "volume_count": len(volumes), "volume_used_percent": round(used / total * 100, 1) if total else None,
                "volume_problem_count": sum(1 for item in volumes if str(item.get("status") or "normal").lower() not in {"normal", ""}),
                "volumes": volumes}


ADAPTERS: dict[str, Adapter] = {
    "health": HealthAdapter(), "qnap_local": QnapLocalAdapter(), "qnap_snmp": QnapSnmpAdapter(),
    "qnap_qts_api": QnapQtsApiAdapter(),
    "emby": EmbyAdapter(), "jellyfin": JellyfinAdapter(), "plex": PlexAdapter(), "audiobookshelf": AudiobookshelfAdapter(),
    "qbittorrent": QBittorrentAdapter(), "transmission": TransmissionAdapter(),
    "moviepilot_v3": MoviePilotV3Adapter(), "servarr": ServarrAdapter(), "immich": ImmichAdapter(),
    "syncthing": SyncthingAdapter(), "nextcloud": NextcloudAdapter(), "adguard": AdGuardAdapter(),
    "home_assistant": HomeAssistantAdapter(), "frigate": FrigateAdapter(), "portainer": PortainerAdapter(),
    "ollama": OllamaAdapter(), "gitea": GiteaAdapter(), "n8n": N8nAdapter(),
    "sabnzbd": SABnzbdAdapter(), "nzbget": NzbgetAdapter(), "paperless": PaperlessAdapter(),
    "jellyseerr": JellyseerrAdapter(), "minio": MinioAdapter(),
    "emby_compatible": EmbyCompatibleAdapter(), "clouddrive2": CloudDrive2Adapter(), "nezha": NezhaAdapter(),
    "openlist": OpenListAdapter(), "synology_dsm": SynologyDsmAdapter(),
}
