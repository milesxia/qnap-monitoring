from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.parse
import xml.etree.ElementTree as ET
from http.cookiejar import CookieJar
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
        raise IntegrationError("action_not_supported", "This integration does not expose the requested operation", 400)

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
            raise IntegrationError("base_url_required", "A service URL is required", 422)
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
            raise IntegrationError("qnap_metrics_unavailable", "Local QNAP metrics are unavailable")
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
            raise IntegrationError("credentials_required", "QNAP username and password are required", 422)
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
            raise IntegrationError("qnap_2sv_required", "QNAP account requires two-step verification; use a dedicated API account or SNMP integration", 401)
        if passed not in {"1", "true", "True"} or not sid:
            raise IntegrationError("qnap_authentication_failed", "QNAP rejected the API credentials", 401)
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
            raise IntegrationError("qnap_invalid_system_response", "QNAP returned an unexpected system-settings response")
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
            raise IntegrationError("too_many_shared_folders", "At most 50 shared folders can be queried", 422)
        for name in names:
            share_name = str(name).strip()[:128]
            if not share_name:
                continue
            data = request_json(base, "/cgi-bin/filemanager/utilRequest.cgi",
                                query={"sid": sid, "func": "get_shared_folder_info", "name": share_name, "refresh": "0"},
                                timeout=self.timeout(instance), verify_tls=self.tls(instance))
            rows = data.get("datas", []) if isinstance(data, dict) else []
            if isinstance(data, dict) and "status" in data and str(data.get("status")) != "1":
                raise IntegrationError("qnap_storage_query_failed", "QNAP could not return shared-folder storage information")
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
            raise IntegrationError("snmp_host_required", "A valid SNMP host is required", 422)
        port = parsed_target.port or 161
        target = f"udp6:[{host}]:{port}" if ":" in str(host) else f"udp:{host}:{port}"
        version = str(creds.get("snmp_version", "3"))
        config_lines = []
        def conf_quote(value: Any) -> str:
            text = str(value)
            if "\n" in text or "\r" in text or "\x00" in text:
                raise IntegrationError("invalid_snmp_credentials", "SNMP credentials contain invalid characters", 422)
            return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'

        if version == "3":
            username = str(creds.get("username", ""))
            if not username or len(username) > 128 or any(ch.isspace() for ch in username):
                raise IntegrationError("snmp_username_required", "SNMPv3 username must be a non-empty value without whitespace", 422)
            if creds.get("privacy_password") and not creds.get("auth_password"):
                raise IntegrationError("snmp_auth_required_for_privacy", "SNMPv3 privacy requires authentication", 422)
            level = "authPriv" if creds.get("privacy_password") else ("authNoPriv" if creds.get("auth_password") else "noAuthNoPriv")
            auth_protocol = str(creds.get("auth_protocol", "SHA")).upper()
            privacy_protocol = str(creds.get("privacy_protocol", "AES")).upper()
            if level in {"authPriv", "authNoPriv"} and auth_protocol not in {"MD5", "SHA"}:
                raise IntegrationError("unsupported_snmp_auth_protocol", "SNMPv3 auth protocol must be MD5 or SHA", 422)
            if level == "authPriv" and privacy_protocol not in {"DES", "AES"}:
                raise IntegrationError("unsupported_snmp_privacy_protocol", "SNMPv3 privacy protocol must be DES or AES", 422)
            config_lines += ["defVersion 3", f"defSecurityName {conf_quote(username)}", f"defSecurityLevel {level}"]
            if level in {"authPriv", "authNoPriv"}:
                config_lines += [f"defAuthType {auth_protocol}", f"defAuthPassphrase {conf_quote(creds.get('auth_password', ''))}"]
            if level == "authPriv":
                config_lines += [f"defPrivType {privacy_protocol}", f"defPrivPassphrase {conf_quote(creds.get('privacy_password', ''))}"]
        elif version == "2c":
            community = str(creds.get("community", ""))
            if not community or len(community) > 256 or "\n" in community or "\r" in community:
                raise IntegrationError("snmp_community_required", "SNMPv2c community is required", 422)
            config_lines += ["defVersion 2c", f"defCommunity {conf_quote(community)}"]
        else:
            raise IntegrationError("unsupported_snmp_version", "Only SNMPv3 and SNMPv2c are supported", 422)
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
                raise IntegrationError("snmp_client_unavailable", "Net-SNMP client is unavailable in this image") from exc
            except subprocess.TimeoutExpired as exc:
                raise IntegrationError("snmp_timeout", "SNMP request timed out") from exc
            if completed.returncode != 0:
                raise IntegrationError("snmp_request_failed", "SNMP request failed; check host, version and credentials")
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


class EmbyAdapter(Adapter):
    adapter_id = "emby"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        key = str(self.creds(instance).get("api_key", ""))
        if not key:
            raise IntegrationError("api_key_required", "Emby API key is required", 422)
        headers = {"X-Emby-Token": key}
        base = self.base(instance)
        info = request_json(base, "/System/Info", headers=headers, timeout=self.timeout(instance), verify_tls=self.tls(instance))
        sessions = bounded_list(request_json(base, "/Sessions", headers=headers, timeout=self.timeout(instance), verify_tls=self.tls(instance)), 100)
        counts = request_json(base, "/Items/Counts", headers=headers, timeout=self.timeout(instance), verify_tls=self.tls(instance))
        playing = []
        for item in sessions:
            if isinstance(item, dict) and item.get("NowPlayingItem"):
                media = item.get("NowPlayingItem") or {}
                playing.append({"user": item.get("UserName"), "device": item.get("DeviceName"),
                                "item": media.get("Name"), "series": media.get("SeriesName"),
                                "transcoding": bool((item.get("TranscodingInfo") or {}).get("IsVideoDirect" ) is False or item.get("TranscodingInfo"))})
        media_total = sum(value for value in (counts or {}).values() if isinstance(value, (int, float)))
        return {"health": "ok", "version": info.get("Version"), "server_name": info.get("ServerName"),
                "media_total_items": media_total, "media_counts": safe_json(counts), "active_sessions": len(playing), "playing": playing}


class JellyfinAdapter(EmbyAdapter):
    adapter_id = "jellyfin"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        key = str(self.creds(instance).get("api_key", ""))
        if not key:
            raise IntegrationError("api_key_required", "Jellyfin API key is required", 422)
        headers = {"X-Emby-Token": key}
        base = self.base(instance)
        info = request_json(base, "/System/Info/Public", headers=headers, timeout=self.timeout(instance), verify_tls=self.tls(instance))
        sessions = bounded_list(request_json(base, "/Sessions", headers=headers, timeout=self.timeout(instance), verify_tls=self.tls(instance)), 100)
        counts = request_json(base, "/Items/Counts", headers=headers, timeout=self.timeout(instance), verify_tls=self.tls(instance))
        playing = []
        for item in sessions:
            if isinstance(item, dict) and item.get("NowPlayingItem"):
                media = item.get("NowPlayingItem") or {}
                playing.append({"user": item.get("UserName"), "device": item.get("DeviceName"), "item": media.get("Name"),
                                "series": media.get("SeriesName"), "transcoding": bool(item.get("TranscodingInfo"))})
        media_total = sum(value for value in (counts or {}).values() if isinstance(value, (int, float)))
        return {"health": "ok", "version": info.get("Version"), "server_name": info.get("ServerName"),
                "media_total_items": media_total, "media_counts": safe_json(counts), "active_sessions": len(playing), "playing": playing}


class AudiobookshelfAdapter(Adapter):
    adapter_id = "audiobookshelf"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        token = str(self.creds(instance).get("token", ""))
        if not token:
            raise IntegrationError("token_required", "Audiobookshelf API key is required", 422)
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
            raise IntegrationError("token_required", "Plex token is required", 422)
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
            raise IntegrationError("credentials_required", "qBittorrent WebUI username and password are required", 422)
        _, headers = self._call(instance, "/api/v2/auth/login", "POST", {"username": creds["username"], "password": creds["password"]})
        cookie = headers.get("Set-Cookie") or headers.get("set-cookie")
        if not cookie:
            raise IntegrationError("authentication_failed", "qBittorrent did not issue a session cookie", 401)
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
            raise IntegrationError("invalid_upstream_json", "qBittorrent returned invalid JSON") from exc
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
        allowed = {"pause": "stop", "resume": "start", "recheck": "recheck"}
        if action not in allowed:
            return super().action(instance, action, payload)
        hashes = payload.get("hashes")
        if not isinstance(hashes, list) or not hashes or len(hashes) > 50:
            raise IntegrationError("invalid_hashes", "Provide 1 to 50 torrent hashes", 422)
        clean = []
        for value in hashes:
            item = str(value).lower()
            if not re.fullmatch(r"[a-f0-9]{40,64}", item):
                raise IntegrationError("invalid_hash", "Torrent hash format is invalid", 422)
            clean.append(item)
        cookie = self._login(instance)
        self._call(instance, "/api/v2/torrents/" + allowed[action], "POST", {"hashes": "|".join(clean)}, cookie)
        return {"ok": True, "action": action, "affected": len(clean)}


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
                    raise IntegrationError("transmission_session_failed", "Transmission did not provide a session identifier")
                continue
            try:
                response = json.loads(raw.decode() or "{}")
            except json.JSONDecodeError as exc:
                raise IntegrationError("invalid_upstream_json", "Transmission returned invalid JSON") from exc
            if response.get("result") != "success":
                raise IntegrationError("transmission_rpc_error", "Transmission RPC returned an error")
            return response.get("arguments", {})
        raise IntegrationError("transmission_session_failed", "Transmission RPC session negotiation failed")

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        stats = self._rpc(instance, "session-stats")
        torrents = self._rpc(instance, "torrent-get", {"fields": ["id", "name", "status", "percentDone", "rateDownload", "rateUpload", "eta", "uploadedEver", "downloadedEver"]}).get("torrents", [])
        return {"health": "ok", "download_speed": stats.get("downloadSpeed", 0), "upload_speed": stats.get("uploadSpeed", 0),
                "torrent_count": len(torrents), "active_torrent_count": stats.get("activeTorrentCount", 0),
                "paused_torrent_count": stats.get("pausedTorrentCount", 0), "torrents": safe_json(torrents[:200])}

    def action(self, instance: dict[str, Any], action: str, payload: dict[str, Any]) -> dict[str, Any]:
        methods = {"pause": "torrent-stop", "resume": "torrent-start", "verify": "torrent-verify"}
        if action not in methods:
            return super().action(instance, action, payload)
        ids = payload.get("ids")
        if not isinstance(ids, list) or not ids or len(ids) > 50 or any(not isinstance(x, int) or x < 1 for x in ids):
            raise IntegrationError("invalid_torrent_ids", "Provide 1 to 50 positive torrent IDs", 422)
        self._rpc(instance, methods[action], {"ids": ids})
        return {"ok": True, "action": action, "affected": len(ids)}


class MoviePilotV3Adapter(Adapter):
    adapter_id = "moviepilot_v3"
    ENDPOINTS = {
        "system": "/api/v1/dashboard/system", "statistics": "/api/v1/dashboard/statistic",
        "storage": "/api/v1/dashboard/storage", "downloader": "/api/v1/dashboard/downloader",
        "schedule": "/api/v1/dashboard/schedule", "downloads": "/api/v1/download/",
        "subscriptions": "/api/v1/subscribe/", "download_history": "/api/v1/history/download",
        "transfer_history": "/api/v1/history/transfer", "transfer_queue": "/api/v1/transfer/queue",
        "playing": "/api/v1/mediaserver/playing",
    }

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        key = str(self.creds(instance).get("api_key", ""))
        if not key:
            raise IntegrationError("api_key_required", "MoviePilot V3 API Key is required", 422)
        headers = {"X-API-KEY": key}
        base = self.base(instance)
        ping_raw = request_text(base, "/api/v1/system/ping", headers=headers, timeout=self.timeout(instance), verify_tls=self.tls(instance), max_bytes=64_000)
        try:
            ping_value = json.loads(ping_raw)
        except json.JSONDecodeError:
            ping_value = ping_raw.strip()[:500]
        result: dict[str, Any] = {"health": "ok", "ping": safe_json(ping_value), "api_version": "V3 /api/v1"}
        errors = {}
        for name, path in self.ENDPOINTS.items():
            try:
                value = request_json(base, path, headers=headers, timeout=self.timeout(instance), verify_tls=self.tls(instance))
                result[name] = safe_json(value)
            except IntegrationError as exc:
                errors[name] = exc.code
        result["partial_errors"] = errors
        result["capability_note"] = "API paths follow MoviePilot V3 OpenAPI; REST base uses /api/v1, Servarr-compatible routes may use /api/v3."
        return result


class ServarrAdapter(Adapter):
    adapter_id = "servarr"

    def collect(self, instance: dict[str, Any]) -> dict[str, Any]:
        provider = instance["provider_id"]
        key = str(self.creds(instance).get("api_key", ""))
        if not key:
            raise IntegrationError("api_key_required", "Servarr API key is required", 422)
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
            raise IntegrationError("api_key_required", "Immich API key is required", 422)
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
            raise IntegrationError("api_key_required", "Syncthing API key is required", 422)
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
            raise IntegrationError("credentials_required", "Nextcloud username and app password are required", 422)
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
            raise IntegrationError("token_required", "Home Assistant long-lived access token is required", 422)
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
            raise IntegrationError("api_key_required", "n8n API key is required", 422)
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
            raise IntegrationError("credentials_required", "NZBGet RPC username and password are required", 422)
        headers = {"Authorization": basic_auth(str(creds["username"]), str(creds["password"]))}
        response = request_json(self.base(instance), "/jsonrpc", method="POST", headers=headers,
                                data={"method": method, "params": params or [], "id": "qnap-monitoring"},
                                timeout=self.timeout(instance), verify_tls=self.tls(instance))
        if not isinstance(response, dict) or response.get("error"):
            raise IntegrationError("nzbget_rpc_error", "NZBGet JSON-RPC returned an error")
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
            raise IntegrationError("token_required", "Paperless-ngx API token is required", 422)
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
            raise IntegrationError("api_key_required", "SABnzbd API key is required", 422)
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
            raise IntegrationError("api_key_required", "Jellyseerr/Overseerr API key is required", 422)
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
}
