#!/usr/bin/env python3
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import select
import socket
import subprocess
import threading
import time
from http import cookies


RPM_RE = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*rpm", re.IGNORECASE)
MODEL_RE = re.compile(
    r"\b((?:TS|TVS|TBS|TES|TL|TR|GM|ES|EC|HS|QGD|QVP|QWU|QuCPE|QuTS)[-A-Za-z0-9]+)\b",
    re.IGNORECASE,
)
CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
HAL_CACHE_LOCK = threading.Lock()
HAL_CACHE = {}


def _read_text(path, default=""):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read().strip()
    except OSError:
        return default


def _atomic_json_write(filename, data):
    directory = os.path.dirname(filename) or "."
    os.makedirs(directory, exist_ok=True)
    temporary = "%s.%s.%s.tmp" % (filename, os.getpid(), secrets.token_hex(4))
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(temporary, 0o600)
    os.replace(temporary, filename)


def _clean_name(value, minimum=1, maximum=64):
    value = " ".join(str(value or "").strip().split())
    if not minimum <= len(value) <= maximum:
        raise ValueError("设备名称长度必须为 %s 至 %s 个字符" % (minimum, maximum))
    if CONTROL_RE.search(value):
        raise ValueError("设备名称不能包含控制字符")
    return value


class SettingsStore:
    def __init__(self, filename, default_display_name):
        self.filename = filename
        self.lock = threading.RLock()
        self.data = None
        self._load_or_create(default_display_name)

    def _load_or_create(self, default_display_name):
        with self.lock:
            try:
                with open(self.filename, "r", encoding="utf-8") as handle:
                    loaded = json.load(handle)
                if not isinstance(loaded, dict):
                    raise ValueError("invalid settings")
                loaded["display_name"] = _clean_name(loaded.get("display_name"))
                self.data = loaded
                return
            except FileNotFoundError:
                pass
            except Exception:
                try:
                    os.replace(
                        self.filename,
                        self.filename + ".invalid-" + str(int(time.time())),
                    )
                except OSError:
                    pass
            self.data = {
                "version": 1,
                "display_name": _clean_name(default_display_name or "QNAP NAS"),
                "updated_at": int(time.time()),
            }
            _atomic_json_write(self.filename, self.data)

    def display_name(self):
        with self.lock:
            return self.data["display_name"]

    def snapshot(self):
        with self.lock:
            return json.loads(json.dumps(self.data, ensure_ascii=False))

    def update(self, display_name):
        with self.lock:
            self.data["display_name"] = _clean_name(display_name)
            self.data["updated_at"] = int(time.time())
            _atomic_json_write(self.filename, self.data)
            return self.snapshot()


class SessionManager:
    def __init__(self, secret_file, cookie_name="qnap_monitor_session", ttl_seconds=604800):
        self.secret_file = secret_file
        self.cookie_name = cookie_name
        self.ttl_seconds = max(1800, min(int(ttl_seconds), 2592000))
        self.secret = self._load_secret()

    def _load_secret(self):
        try:
            raw = _read_text(self.secret_file)
            if re.fullmatch(r"[0-9a-fA-F]{64,128}", raw):
                return bytes.fromhex(raw)
        except Exception:
            pass
        directory = os.path.dirname(self.secret_file) or "."
        os.makedirs(directory, exist_ok=True)
        secret = secrets.token_bytes(32)
        temporary = "%s.%s.tmp" % (self.secret_file, os.getpid())
        with open(temporary, "w", encoding="ascii") as handle:
            handle.write(secret.hex() + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, self.secret_file)
        return secret

    @staticmethod
    def _b64encode(payload):
        return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")

    @staticmethod
    def _b64decode(value):
        padding = "=" * ((4 - len(value) % 4) % 4)
        return base64.urlsafe_b64decode((value + padding).encode("ascii"))

    def issue(self, username, revision):
        now = int(time.time())
        payload = {
            "u": str(username),
            "r": str(revision),
            "iat": now,
            "exp": now + self.ttl_seconds,
            "n": secrets.token_hex(8),
        }
        encoded = self._b64encode(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        )
        signature = hmac.new(self.secret, encoded.encode("ascii"), hashlib.sha256).digest()
        return encoded + "." + self._b64encode(signature)

    def verify(self, token, username, revision):
        if not token or "." not in token:
            return None
        encoded, supplied = token.split(".", 1)
        try:
            supplied_bytes = self._b64decode(supplied)
            expected = hmac.new(self.secret, encoded.encode("ascii"), hashlib.sha256).digest()
            if not hmac.compare_digest(supplied_bytes, expected):
                return None
            payload = json.loads(self._b64decode(encoded).decode("utf-8"))
            now = int(time.time())
            if int(payload.get("exp", 0)) <= now:
                return None
            if int(payload.get("iat", 0)) > now + 60:
                return None
            if not hmac.compare_digest(str(payload.get("u", "")), str(username)):
                return None
            if not hmac.compare_digest(str(payload.get("r", "")), str(revision)):
                return None
            return payload
        except Exception:
            return None

    def extract(self, cookie_header):
        if not cookie_header:
            return ""
        jar = cookies.SimpleCookie()
        try:
            jar.load(cookie_header)
        except cookies.CookieError:
            return ""
        morsel = jar.get(self.cookie_name)
        return morsel.value if morsel else ""

    def cookie_header(self, token, secure=False):
        parts = [
            "%s=%s" % (self.cookie_name, token),
            "Path=/",
            "HttpOnly",
            "SameSite=Lax",
            "Max-Age=%s" % self.ttl_seconds,
        ]
        if secure:
            parts.append("Secure")
        return "; ".join(parts)

    def clear_cookie_header(self, secure=False):
        parts = [
            "%s=" % self.cookie_name,
            "Path=/",
            "HttpOnly",
            "SameSite=Lax",
            "Max-Age=0",
            "Expires=Thu, 01 Jan 1970 00:00:00 GMT",
        ]
        if secure:
            parts.append("Secure")
        return "; ".join(parts)


class LoginLimiter:
    def __init__(self, max_failures=5, window_seconds=300, block_seconds=600):
        self.max_failures = int(max_failures)
        self.window_seconds = int(window_seconds)
        self.block_seconds = int(block_seconds)
        self.lock = threading.Lock()
        self.failures = {}
        self.blocked = {}

    def retry_after(self, key):
        now = time.time()
        with self.lock:
            until = self.blocked.get(key, 0)
            if until <= now:
                self.blocked.pop(key, None)
                return 0
            return int(until - now) + 1

    def fail(self, key):
        now = time.time()
        with self.lock:
            rows = [stamp for stamp in self.failures.get(key, []) if now - stamp <= self.window_seconds]
            rows.append(now)
            self.failures[key] = rows
            if len(rows) >= self.max_failures:
                self.blocked[key] = now + self.block_seconds
                self.failures[key] = []
                return self.block_seconds
            return 0

    def success(self, key):
        with self.lock:
            self.failures.pop(key, None)
            self.blocked.pop(key, None)


def _run_chroot(host_root, args, timeout=5):
    if not args or not args[0].startswith("/"):
        return 1, "", "invalid host command"
    executable = os.path.join(host_root, args[0].lstrip("/"))
    if not os.path.isfile(executable):
        return 127, "", "host command not found: " + args[0]
    try:
        result = subprocess.run(
            ["chroot", host_root] + list(args),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
            check=False,
            env={"PATH": "/sbin:/bin:/usr/sbin:/usr/bin"},
        )
        return result.returncode, result.stdout.strip(), result.stderr.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, "", str(exc)


def _candidate_model(value):
    value = " ".join(str(value or "").strip().strip('"').split())
    if not value or len(value) > 80:
        return ""
    match = MODEL_RE.search(value)
    return match.group(1).upper() if match else ""


def _generic_model(value):
    upper = str(value or "").upper()
    return bool(re.search(r"(?:^|-)X[0-9A-Z]", upper))


def detect_model(host_root, sys_root, config_root):
    candidates = []

    code, output, _ = _run_chroot(host_root, ["/sbin/getsysinfo", "model"], timeout=4)
    if code == 0 or output:
        model = _candidate_model(output)
        if model:
            candidates.append(model)

    for filename in (
        os.path.join(host_root, "etc", "model.conf"),
        os.path.join(host_root, "etc", "config", "model.conf"),
        os.path.join(host_root, "etc", "default_config", "model.conf"),
        os.path.join(host_root, "etc", "platform.conf"),
    ):
        text = _read_text(filename)
        if not text:
            continue
        for raw in text.splitlines():
            if "=" not in raw:
                continue
            key, value = raw.split("=", 1)
            normalized = re.sub(r"[^a-z0-9]", "", key.lower())
            if normalized not in (
                "model",
                "modelname",
                "displaymodel",
                "productmodel",
                "nasmodel",
            ):
                continue
            model = _candidate_model(value)
            if model:
                candidates.append(model)

    for filename in (
        os.path.join(sys_root, "class", "dmi", "id", "product_name"),
        os.path.join(host_root, "sys", "class", "dmi", "id", "product_name"),
    ):
        model = _candidate_model(_read_text(filename))
        if model:
            candidates.append(model)

    ulinux = _read_text(os.path.join(config_root, "uLinux.conf"))
    for raw in ulinux.splitlines():
        if "=" not in raw:
            continue
        key, value = raw.split("=", 1)
        if key.strip().lower() in ("display_model", "model", "model_name"):
            model = _candidate_model(value)
            if model:
                candidates.append(model)

    seen = []
    for model in candidates:
        if model not in seen:
            seen.append(model)
    for model in seen:
        if not _generic_model(model):
            return model
    return seen[0] if seen else "QNAP NAS"


def detect_qts_hostname(host_root, config_root, fallback="QNAP NAS"):
    code, output, _ = _run_chroot(
        host_root,
        ["/sbin/getcfg", "System", "Server Name", "-f", "/etc/config/uLinux.conf"],
        timeout=4,
    )
    if code == 0 and output:
        try:
            return _clean_name(output)
        except ValueError:
            pass

    text = _read_text(os.path.join(config_root, "uLinux.conf"))
    for raw in text.splitlines():
        if "=" not in raw:
            continue
        key, value = raw.split("=", 1)
        normalized = re.sub(r"[^a-z0-9]", "", key.lower())
        if normalized in ("servername", "hostname", "nasname"):
            try:
                return _clean_name(value.strip().strip('"'))
            except ValueError:
                pass
    try:
        return _clean_name(fallback)
    except ValueError:
        return "QNAP NAS"


def _parse_hal_counts(text):
    lines = [line.rstrip() for line in str(text or "").splitlines() if line.strip()]
    for header_index, header_line in enumerate(lines):
        if "enc_sys_id" not in header_line or "fan_no" not in header_line or "cpu_fan_no" not in header_line:
            continue
        headers = re.split(r"\s+", header_line.strip())
        for row in lines[header_index + 1:]:
            if "enc_sys_id" in row or row.lower().startswith("enclosure"):
                continue
            columns = row.split("\t") if "\t" in row else re.split(r"\s+", row.strip())
            columns = [column.strip() for column in columns]
            mapping = {}
            if len(columns) == len(headers):
                mapping = dict(zip(headers, columns))
            else:
                tail_names = [
                    name
                    for name in ("disk_no", "fan_no", "cpu_fan_no", "temp_no", "gpio_no")
                    if name in headers
                ]
                if tail_names and len(columns) >= len(tail_names):
                    mapping.update(dict(zip(tail_names, columns[-len(tail_names):])))
                    if "root" in columns:
                        mapping["enc_sys_id"] = "root"
            if mapping.get("enc_sys_id") != "root":
                continue
            try:
                return int(mapping.get("fan_no", "0")), int(mapping.get("cpu_fan_no", "0"))
            except ValueError:
                continue
    return 0, 0


def _parse_rpm(output):
    match = RPM_RE.search(str(output or ""))
    if not match:
        return None
    try:
        value = float(match.group(1))
    except ValueError:
        return None
    return value if 0 <= value <= 200000 else None


def _declared_fan_counts(host_root):
    counts = {"system": 0, "cpu": 0, "path": ""}
    for filename in (
        os.path.join(host_root, "etc", "model.conf"),
        os.path.join(host_root, "etc", "config", "model.conf"),
        os.path.join(host_root, "etc", "default_config", "model.conf"),
        os.path.join(host_root, "etc", "platform.conf"),
        os.path.join(host_root, "etc", "config", "platform.conf"),
    ):
        text = _read_text(filename)
        if not text:
            continue
        section = ""
        local = {"system": 0, "cpu": 0}
        found = False
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith(("#", ";")):
                continue
            if line.startswith("[") and "]" in line:
                section = re.sub(r"\s+", " ", line[1:line.index("]")].strip().lower())
                continue
            if section not in ("system fan", "cpu fan") or "=" not in line:
                continue
            key = line.split("=", 1)[0].strip()
            match = re.fullmatch(r"(?i)fan[_-]?(\d+)", key)
            if not match:
                continue
            role = "cpu" if section == "cpu fan" else "system"
            local[role] = max(local[role], int(match.group(1)))
            found = True
        if found:
            counts.update(local)
            counts["path"] = filename
            break
    return counts


def _scan_hal_cpu_uncached(host_root, timeout, max_index):
    counts = _declared_fan_counts(host_root)
    enum_code, enum_output, enum_error = _run_chroot(host_root, ["/sbin/hal_app", "--se_enum"], timeout)
    available = enum_code != 127
    hal_system, hal_cpu = _parse_hal_counts(enum_output)
    if hal_system <= 0 and hal_cpu <= 0:
        info_code, info_output, info_error = _run_chroot(
            host_root,
            ["/sbin/hal_app", "--se_getinfo=0"],
            timeout,
        )
        available = available or info_code != 127
        parsed_system, parsed_cpu = _parse_hal_counts(info_output)
        hal_system = parsed_system or hal_system
        hal_cpu = parsed_cpu or hal_cpu
        if not enum_error:
            enum_error = info_error

    system_count = hal_system or counts["system"]
    cpu_count = hal_cpu or counts["cpu"]
    probe_limit = min(max(4, int(max_index)), max(4, system_count + cpu_count + 2))
    probed = []
    errors = []
    for index in range(probe_limit):
        code, output, error = _run_chroot(
            host_root,
            ["/sbin/hal_app", "--se_sys_get_fan", "enc_sys_id=root", "obj_index=%s" % index],
            timeout,
        )
        available = available or code != 127
        rpm = _parse_rpm(output + "\n" + error)
        if rpm is None:
            continue
        probed.append({"index": index, "rpm": rpm, "output": output + "\n" + error})

    explicit = [row for row in probed if "cpu" in row["output"].lower()]
    cpu_candidates = []
    classification = ""
    if explicit:
        cpu_candidates = explicit[: cpu_count or len(explicit)]
        classification = "hal_explicit_cpu"
    elif cpu_count > 0:
        expected = set(range(system_count, system_count + cpu_count))
        indexed = [row for row in probed if row["index"] in expected]
        if len(indexed) == cpu_count:
            cpu_candidates = indexed
            classification = "hal_declared_cpu_index"

    fans = []
    for sequence, row in enumerate(sorted(cpu_candidates, key=lambda item: item["index"]), 1):
        fans.append(
            {
                "name": "CPU 风扇" if sequence == 1 else "CPU 风扇 %s" % sequence,
                "rpm": row["rpm"],
                "source": "qnap_hal",
                "type": "cpu",
                "chip": "qnap-hal",
                "channel": str(row["index"]),
                "classification": classification,
            }
        )

    if enum_error and not available:
        errors.append(enum_error[:160])
    diagnostics = {
        "hal_available": bool(available),
        "hal_system_fan_count": system_count,
        "hal_cpu_fan_count": cpu_count,
        "hal_probed_count": len(probed),
        "hal_cpu_detected": len(fans),
        "hal_count_source": "hal" if (hal_system or hal_cpu) else ("model_config" if counts["path"] else "none"),
        "hal_model_config_path": counts["path"],
        "hal_error": " | ".join(errors),
    }
    return fans, diagnostics


def scan_hal_cpu_fans(host_root, timeout=3.0, max_index=16, cache_seconds=600.0):
    key = (host_root, float(timeout), int(max_index))
    now = time.monotonic()
    with HAL_CACHE_LOCK:
        cached = HAL_CACHE.get(key)
        if cached and now - cached[0] < float(cache_seconds):
            fans, diagnostics = cached[1]
            result_diag = dict(diagnostics)
            result_diag["hal_cache"] = True
            return json.loads(json.dumps(fans)), result_diag

    result = _scan_hal_cpu_uncached(host_root, float(timeout), int(max_index))
    with HAL_CACHE_LOCK:
        HAL_CACHE[key] = (now, result)
    fans, diagnostics = result
    result_diag = dict(diagnostics)
    result_diag["hal_cache"] = False
    return json.loads(json.dumps(fans)), result_diag


def tunnel_websocket(handler, upstream_host, upstream_port, username, forwarded_prefix="/grafana"):
    upstream = None
    try:
        upstream = socket.create_connection((upstream_host, int(upstream_port)), timeout=10)
        original_host = handler.headers.get("Host", "")
        client_ip = handler.client_address[0] if handler.client_address else ""
        forwarded_for = handler.headers.get("X-Forwarded-For", "").strip()
        forwarded_for = ", ".join(value for value in (forwarded_for, client_ip) if value)
        protocol = handler.headers.get("X-Forwarded-Proto", "http").split(",", 1)[0].strip()

        lines = ["%s %s HTTP/1.1" % (handler.command, handler.path)]
        skipped = {
            "authorization",
            "connection",
            "content-length",
            "cookie",
            "host",
            "proxy-authorization",
            "proxy-connection",
            "upgrade",
            "x-webauth-user",
        }
        for key, value in handler.headers.items():
            if key.lower() in skipped:
                continue
            lines.append("%s: %s" % (key, value))
        lines.extend(
            [
                "Host: %s" % (original_host or (upstream_host + ":" + str(upstream_port))),
                "Connection: Upgrade",
                "Upgrade: websocket",
                "X-Forwarded-Host: %s" % original_host,
                "X-Forwarded-Proto: %s" % protocol,
                "X-Forwarded-Prefix: %s" % forwarded_prefix,
                "X-Forwarded-For: %s" % forwarded_for,
                "X-WEBAUTH-USER: %s" % username,
                "",
                "",
            ]
        )
        upstream.sendall("\r\n".join(lines).encode("latin-1", errors="replace"))

        response = b""
        while b"\r\n\r\n" not in response and len(response) < 65536:
            chunk = upstream.recv(4096)
            if not chunk:
                break
            response += chunk
        if not response:
            return "Grafana WebSocket 未返回握手响应"
        handler.connection.sendall(response)
        status_line = response.split(b"\r\n", 1)[0]
        if b" 101 " not in status_line:
            handler.close_connection = True
            return ""

        handler.close_connection = True
        sockets = [handler.connection, upstream]
        while True:
            readable, _, exceptional = select.select(sockets, [], sockets, 60)
            if exceptional:
                break
            if not readable:
                continue
            for current in readable:
                peer = upstream if current is handler.connection else handler.connection
                try:
                    payload = current.recv(65536)
                except OSError:
                    payload = b""
                if not payload:
                    return ""
                peer.sendall(payload)
    except Exception as exc:
        return str(exc)[:240]
    finally:
        if upstream is not None:
            try:
                upstream.close()
            except OSError:
                pass
    return ""
