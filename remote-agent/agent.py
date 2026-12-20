#!/usr/bin/env python3
"""QNAP Monitoring V11 Remote Agent.

The Agent makes outbound HTTPS requests to the panel. It never exposes the
Docker socket or an inbound management port. Only fixed Docker/Compose
operations are executable; arbitrary shell commands are not accepted.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import ipaddress
import hmac
import json
import os
import platform
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

VERSION = "1.1.0"
DEFAULT_CONFIG = Path(os.environ.get("QNAP_AGENT_CONFIG", "/etc/qnap-monitoring-agent/agent.json"))
MAX_RESULT = 900_000


class AgentError(RuntimeError):
    pass


def _json_bytes(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")


def _safe_roots(values):
    result = []
    for value in values or ["/share/Container"]:
        if not isinstance(value, str) or not value.startswith("/") or ".." in value.split("/") or "\\" in value:
            continue
        path = os.path.normpath(value)
        if path not in result:
            result.append(path)
    return result or ["/share/Container"]


def _write_config(path: Path, config: dict):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path.parent, 0o700)
    temp = path.with_name("." + path.name + "." + secrets.token_hex(8) + ".tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    fd = os.open(temp, flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(_json_bytes(config))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
        os.chmod(path, 0o600)
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass


def _load_config(path: Path):
    info = path.lstat()
    if not path.is_file() or path.is_symlink() or info.st_mode & 0o077:
        raise AgentError("Agent config must be a regular file with mode 0600")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not data.get("agent_id") or not data.get("agent_secret"):
        raise AgentError("Agent config is incomplete")
    docker_binary = str(data.get("docker_binary") or "docker")
    if not __import__("re").fullmatch(r"(?:[A-Za-z0-9_.-]+|/[A-Za-z0-9_./-]+)", docker_binary) or ".." in docker_binary.split("/"):
        raise AgentError("Agent docker_binary is invalid")
    data["docker_binary"] = docker_binary
    parsed = urllib.parse.urlsplit(str(data.get("panel_url") or ""))
    if parsed.scheme != "https":
        allowed_http = bool(data.get("allow_http_private")) and parsed.scheme == "http" and parsed.hostname
        if allowed_http:
            try:
                address = ipaddress.ip_address(parsed.hostname)
                allowed_http = address.is_private and not (address.is_loopback or address.is_link_local or address.is_unspecified or address.is_multicast)
            except ValueError:
                allowed_http = False
        if not allowed_http:
            raise AgentError("Agent panel_url must use HTTPS")
    return data


def _tls_context(config):
    ca = config.get("ca_bundle")
    return ssl.create_default_context(cafile=ca if ca else None)


def _request(panel_url: str, method: str, path: str, body: bytes, config=None, timeout=15):
    base = panel_url.rstrip("/")
    url = base + path
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if config:
        timestamp = str(int(time.time()))
        nonce = secrets.token_urlsafe(18)
        digest = hashlib.sha256(body).hexdigest()
        text = "\n".join((timestamp, nonce, method.upper(), path, digest)).encode("utf-8")
        signature = hmac.new(config["agent_secret"].encode("utf-8"), text, hashlib.sha256).hexdigest()
        headers.update({"X-QNAP-Agent-ID": config["agent_id"], "X-QNAP-Agent-Timestamp": timestamp,
                        "X-QNAP-Agent-Nonce": nonce, "X-QNAP-Agent-Signature": signature})
    request = urllib.request.Request(url, data=body if method.upper() != "GET" else None,
                                     headers=headers, method=method.upper())
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=_tls_context(config or {})), _NoRedirect())
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read(MAX_RESULT + 1)
            if len(raw) > MAX_RESULT:
                raise AgentError("Panel response exceeded the size limit")
            if response.status == 204:
                return None
            return json.loads(raw.decode("utf-8")) if raw else {}
    except urllib.error.HTTPError as exc:
        if exc.code == 204:
            return None
        raise AgentError("Panel request failed with HTTP " + str(exc.code)) from None
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        raise AgentError("Panel request failed: " + type(exc).__name__) from None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _run(argv, timeout=30, limit=MAX_RESULT):
    if not argv or any(not isinstance(x, str) or "\x00" in x for x in argv):
        raise AgentError("Invalid command arguments")
    try:
        completed = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, timeout=timeout, check=False, shell=False)
    except FileNotFoundError:
        raise AgentError("required executable is unavailable") from None
    except subprocess.TimeoutExpired:
        raise AgentError("operation timed out") from None
    if len(completed.stdout) + len(completed.stderr) > limit:
        raise AgentError("operation output exceeded limit")
    if completed.returncode != 0:
        raise AgentError("operation failed with exit code " + str(completed.returncode))
    return completed.stdout.decode("utf-8", "replace")


def _json_lines(raw):
    rows = []
    for line in raw.splitlines()[:2000]:
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            rows.append(value)
    return rows


def _safe_id(value):
    text = str(value or "")
    if not __import__("re").fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", text):
        raise AgentError("invalid container identifier")
    return text


def _safe_compose_file(value, roots):
    if not isinstance(value, str) or not value.startswith("/") or ".." in value.split("/") or "\\" in value:
        raise AgentError("invalid Compose file path")
    path = Path(value)
    absolute = Path(os.path.abspath(value))
    current = Path("/")
    for part in absolute.parts[1:]:
        current = current / part
        try:
            if current.is_symlink():
                raise AgentError("Compose file path cannot contain symlinks")
        except OSError:
            raise AgentError("Compose file path cannot be inspected") from None
    resolved = path.resolve(strict=True)
    if not resolved.is_file():
        raise AgentError("Compose file must be a regular file")
    allowed = False
    for root in roots:
        root_path = Path(root).resolve(strict=True)
        try:
            resolved.relative_to(root_path)
            allowed = True
            break
        except ValueError:
            continue
    if not allowed:
        raise AgentError("Compose file is outside configured roots")
    return str(resolved)


def _execute_job(job, config):
    docker_bin = str(config.get("docker_binary") or "docker")
    job_type = job.get("job_type")
    payload = job.get("payload") or {}
    if job_type == "docker.info":
        raw = _run([docker_bin, "info", "--format", "{{json .}}"], timeout=20, limit=250_000)
        return {"docker_info": json.loads(raw or "{}")}
    if job_type == "docker.list":
        raw = _run([docker_bin, "ps", "-a", "--no-trunc", "--format", "{{json .}}"], timeout=20, limit=800_000)
        return {"items": _json_lines(raw)}
    if job_type == "docker.stats":
        raw = _run([docker_bin, "stats", "--no-stream", "--no-trunc", "--format", "{{json .}}"], timeout=40, limit=400_000)
        return {"stats": _json_lines(raw)}
    if job_type == "docker.inspect":
        container = _safe_id(payload.get("container"))
        raw = _run([docker_bin, "inspect", container], timeout=20, limit=800_000)
        data = json.loads(raw or "[]")
        return {"item": data[0] if data else {}}
    if job_type == "docker.logs":
        container = _safe_id(payload.get("container"))
        tail = max(1, min(int(payload.get("tail", 200)), 1000))
        raw = _run([docker_bin, "logs", "--timestamps", "--tail", str(tail), container], timeout=20, limit=450_000)
        return {"logs": raw[-450_000:]}
    if job_type == "docker.action":
        container = _safe_id(payload.get("container"))
        action = payload.get("action")
        if action not in {"start", "stop", "restart", "pause", "unpause"}:
            raise AgentError("unsupported Docker action")
        _run([docker_bin, action, container], timeout=45, limit=32_000)
        return {"container": container, "action": action, "status": "completed"}
    if job_type == "compose.list":
        raw = _run([docker_bin, "compose", "ls", "--format", "json"], timeout=20, limit=400_000)
        return {"items": json.loads(raw or "[]")}
    if job_type == "compose.action":
        action = payload.get("action")
        if action not in {"up", "down", "restart", "pull"}:
            raise AgentError("unsupported Compose action")
        compose_file = _safe_compose_file(payload.get("compose_file"), _safe_roots(config.get("compose_roots")))
        argv = [docker_bin, "compose", "-f", compose_file]
        if action == "up":
            argv += ["up", "-d"]
        elif action == "down":
            argv += ["down"]  # Never add --volumes.
        elif action == "restart":
            argv += ["restart"]
        else:
            argv += ["pull"]
        _run(argv, timeout=90, limit=200_000)
        return {"compose_file": compose_file, "action": action, "status": "completed"}
    raise AgentError("unsupported Agent job type")


def _telemetry(config):
    docker_binary = str(config.get("docker_binary") or "docker")
    result = {"hostname": socket.gethostname(), "load_average": None, "memory": {}, "disk": [], "network": {}, "docker_available": shutil.which(docker_binary) is not None}
    try:
        result["load_average"] = list(os.getloadavg())
    except (AttributeError, OSError):
        pass
    try:
        first = Path("/proc/stat").read_text().splitlines()[0].split()
        ticks = [int(value) for value in first[1:9]]
        result["cpu_times"] = [sum(ticks), ticks[3] + ticks[4]]
    except Exception:
        pass
    try:
        values = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, value = line.split(":", 1)
            if key in {"MemTotal", "MemAvailable", "SwapTotal", "SwapFree"}:
                values[key] = int(value.strip().split()[0]) * 1024
        result["memory"] = values
    except Exception:
        pass
    try:
        for line in Path("/proc/net/dev").read_text().splitlines()[2:]:
            name, values = line.split(":", 1)
            fields = values.split()
            if len(fields) >= 9 and name.strip() != "lo":
                result["network"][name.strip()[:32]] = {"rx_bytes": int(fields[0]), "tx_bytes": int(fields[8])}
    except Exception:
        pass
    for root in _safe_roots(config.get("compose_roots"))[:8]:
        try:
            usage = shutil.disk_usage(root)
            result["disk"].append({"path": root, "total": usage.total, "used": usage.used, "free": usage.free})
        except OSError:
            continue
    return result


def _heartbeat(config):
    payload = {"version": VERSION, "platform": platform.system(), "architecture": platform.machine(),
               "capabilities": ["docker.info", "docker.list", "docker.stats", "docker.inspect", "docker.logs", "docker.action", "compose.list", "compose.action"],
               "telemetry": _telemetry(config)}
    return _request(config["panel_url"], "POST", "/api/remote-agent/" + config["agent_id"] + "/heartbeat", _json_bytes(payload), config)


def _poll_job(config):
    path = "/api/remote-agent/" + config["agent_id"] + "/jobs/next"
    return _request(config["panel_url"], "GET", path, b"", config, timeout=15)


def _finish_job(config, job_id, success, result=None, error_code=""):
    payload = {"success": bool(success), "result": result or {}, "error_code": error_code[:100]}
    path = "/api/remote-agent/" + config["agent_id"] + "/jobs/" + job_id + "/result"
    return _request(config["panel_url"], "POST", path, _json_bytes(payload), config)


def enroll(args):
    panel = args.panel_url.rstrip("/")
    parsed = urllib.parse.urlsplit(panel)
    if not parsed.netloc or parsed.username or parsed.password:
        raise AgentError("Panel URL must contain a host and no embedded credentials")
    if parsed.scheme != "https":
        private_http = False
        if args.allow_http_private and parsed.scheme == "http" and parsed.hostname:
            try:
                address = ipaddress.ip_address(parsed.hostname)
                private_http = address.is_private and not (address.is_loopback or address.is_link_local or address.is_unspecified or address.is_multicast)
            except ValueError:
                private_http = False
        if not private_http:
            raise AgentError("Panel URL must use HTTPS; private IP HTTP is allowed only with --allow-http-private")
    payload = {"token": args.token, "hostname": socket.gethostname(), "platform": platform.system(),
               "architecture": platform.machine(), "version": VERSION,
               "capabilities": ["docker.info", "docker.list", "docker.stats", "docker.inspect", "docker.logs", "docker.action", "compose.list", "compose.action"],
               "telemetry": {}}
    result = _request(panel, "POST", "/api/remote-agent/enroll", _json_bytes(payload), None)
    config = {"panel_url": panel, "agent_id": result["agent_id"], "agent_secret": result["agent_secret"],
              "compose_roots": _safe_roots([x.strip() for x in args.compose_roots.split(",") if x.strip()]),
              "ca_bundle": args.ca_bundle or "", "allow_http_private": bool(args.allow_http_private),
              "docker_binary": args.docker_binary, "heartbeat_seconds": 30, "poll_seconds": 5}
    _write_config(Path(args.config), config)
    print("Agent enrolled. Config written with mode 0600:", args.config)


def run_agent(config_path: Path):
    config = _load_config(config_path)
    heartbeat_at = 0
    heartbeat_seconds = max(15, min(int(config.get("heartbeat_seconds", 30)), 120))
    poll_seconds = max(2, min(int(config.get("poll_seconds", 5)), 30))
    while True:
        now = time.time()
        if now - heartbeat_at >= heartbeat_seconds:
            try:
                _heartbeat(config)
                heartbeat_at = now
            except AgentError as exc:
                print("heartbeat:", str(exc), file=sys.stderr, flush=True)
                time.sleep(min(30, poll_seconds * 2))
                continue
        try:
            job = _poll_job(config)
            if job:
                job_id = str(job.get("job_id") or "")
                try:
                    result = _execute_job(job, config)
                    _finish_job(config, job_id, True, result=result)
                except Exception as exc:
                    _finish_job(config, job_id, False, error_code=type(exc).__name__)
        except AgentError as exc:
            print("poll:", str(exc), file=sys.stderr, flush=True)
        time.sleep(poll_seconds)


def main():
    parser = argparse.ArgumentParser(description="QNAP Monitoring V11 Remote Agent")
    sub = parser.add_subparsers(dest="command", required=True)
    p_enroll = sub.add_parser("enroll")
    p_enroll.add_argument("--panel-url", required=True)
    p_enroll.add_argument("--token", required=True)
    p_enroll.add_argument("--config", default=str(DEFAULT_CONFIG))
    p_enroll.add_argument("--compose-roots", default="/share/Container")
    p_enroll.add_argument("--ca-bundle", default="")
    p_enroll.add_argument("--docker-binary", default="docker")
    p_enroll.add_argument("--allow-http-private", action="store_true")
    p_run = sub.add_parser("run")
    p_run.add_argument("--config", default=str(DEFAULT_CONFIG))
    args = parser.parse_args()
    if args.command == "enroll":
        enroll(args)
    else:
        run_agent(Path(args.config))


if __name__ == "__main__":
    main()
