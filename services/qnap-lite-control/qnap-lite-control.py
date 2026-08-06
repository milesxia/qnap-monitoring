#!/usr/bin/env python3
import base64
import glob
import hashlib
import hmac
import http.client
import json
import os
import re
import secrets
import subprocess
import threading
import time
import urllib.request
import urllib.parse
import qnap_runtime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERSION = os.environ.get("QNAP_MONITORING_VERSION", "8.18.2-test")
HOSTNAME = os.environ.get("QNAP_HOSTNAME", "QNAP-NAS")
NAS_IP = os.environ.get("NAS_IP", "192.168.50.1")
SNMP_COMMUNITY = os.environ.get("SNMP_COMMUNITY", "public")
INITIAL_AUTH_USER = (
    os.environ.get("GF_SECURITY_ADMIN_USER")
    or os.environ.get("QNAP_CONTROL_USER")
    or "qnap"
)
INITIAL_AUTH_PASSWORD = (
    os.environ.get("GF_SECURITY_ADMIN_PASSWORD")
    or os.environ.get("QNAP_CONTROL_PASSWORD")
    or "qnap1234"
)
AUTH_FILE = os.environ.get("QNAP_AUTH_FILE", "/data/state/auth.json")
SETTINGS_FILE = os.environ.get("QNAP_SETTINGS_FILE", "/data/state/settings.json")
SESSION_SECRET_FILE = os.environ.get("QNAP_SESSION_SECRET_FILE", "/data/state/session-secret")
SESSION_COOKIE_NAME = os.environ.get("QNAP_SESSION_COOKIE", "qnap_monitor_session")
SESSION_TTL_SECONDS = int(os.environ.get("QNAP_SESSION_TTL_SECONDS", "604800"))
PORT = int(os.environ.get("QNAP_CONTROL_PORT", "3000"))
GRAFANA_HOST = os.environ.get("QNAP_GRAFANA_HOST", "127.0.0.1")
GRAFANA_PORT = int(os.environ.get("QNAP_GRAFANA_PORT", "3001"))
GRAFANA_PREFIX = "/grafana"
PROC_ROOT = os.environ.get("QNAP_REALTIME_PROC_ROOT", "/host-proc")
HOST_ROOT = os.environ.get("QNAP_HOST_ROOT", os.path.join(PROC_ROOT, "1/root"))
SYS_ROOT = os.environ.get("QNAP_REALTIME_SYS_ROOT", "/host-sys")
CONFIG_ROOT = os.environ.get("QNAP_REALTIME_CONFIG_ROOT", "/host-etc-config")
SHARE_ROOT = os.environ.get("QNAP_HOST_SHARE_ROOT", "/share")
SUPERVISOR_CONFIG = os.environ.get("QNAP_SUPERVISOR_CONFIG", "/etc/supervisord.conf")
HTML_PATH = os.environ.get("QNAP_LITE_HTML", "/opt/qnap-lite/index.html")
LOGIN_HTML_PATH = os.environ.get("QNAP_LITE_LOGIN_HTML", "/opt/qnap-lite/login.html")
TOP_N = min(20, max(5, int(os.environ.get("QNAP_LITE_PROCESS_TOP_N", "8"))))
COMMAND_LIMIT = min(300, max(80, int(os.environ.get("QNAP_PROCESS_COMMAND_LIMIT", "100"))))
HAL_TIMEOUT = max(1.0, float(os.environ.get("QNAP_FAN_HAL_TIMEOUT", "3")))
HAL_MAX_INDEX = min(32, max(4, int(os.environ.get("QNAP_FAN_HAL_MAX_INDEX", "16"))))
HAL_REFRESH_SECONDS = max(60.0, float(os.environ.get("QNAP_FAN_HAL_REFRESH_SECONDS", "600")))

FULL_PROGRAMS = (
    "qnap-exporter",
    "qnap-host-exporter",
    "qnap-realtime-exporter",
    "qnap-process-exporter",
    "qnap-pcie-exporter",
    "qnap-fan-exporter",
    "qnap-dashboard-builder",
    "prometheus",
    "grafana",
)

SENSITIVE_RE = re.compile(
    r"(?i)(password|passwd|secret|token|api[_-]?key|access[_-]?key|auth|credential|community)"
    r"(\s*=\s*|\s+)([^\s]+)"
)
HOP_BY_HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
}

STATE_NAMES = {
    "R": "运行",
    "S": "睡眠",
    "D": "不可中断",
    "Z": "僵尸",
    "T": "已停止",
    "t": "跟踪停止",
    "I": "内核空闲",
    "P": "已挂起",
}


class SharedState:
    def __init__(self):
        self.lock = threading.Lock()
        self.data = {
            "version": VERSION,
            "mode": "lite",
            "full_ready": False,
            "switching": False,
            "switch_message": "轻量模式运行中",
            "hostname": HOSTNAME,
            "model": "QNAP NAS",
            "nas_ip": NAS_IP,
            "uptime_seconds": 0,
            "cpu_percent": None,
            "memory": {},
            "network": {},
            "storage": {},
            "temperatures": {},
            "fans": [],
            "fan_diagnostics": {},
            "processes": [],
            "collectors": {},
            "services": {},
            "updated_at": 0,
        }

    def update(self, **values):
        with self.lock:
            self.data.update(values)
            self.data["updated_at"] = time.time()

    def set_key(self, key, value):
        with self.lock:
            self.data[key] = value
            self.data["updated_at"] = time.time()

    def snapshot(self):
        with self.lock:
            return json.loads(json.dumps(self.data, ensure_ascii=False))


STATE = SharedState()
SWITCH_LOCK = threading.Lock()


class AuthStore:
    ROUNDS = 310000

    def __init__(self, filename, initial_username, initial_password):
        self.filename = filename
        self.lock = threading.RLock()
        self.data = None
        self._load_or_create(initial_username, initial_password)

    @staticmethod
    def _validate_username(value):
        value = (value or "").strip()
        if not 3 <= len(value) <= 64:
            raise ValueError("用户名长度必须为 3 至 64 个字符")
        if ":" in value or any(ord(ch) < 32 for ch in value):
            raise ValueError("用户名不能包含冒号或控制字符")
        return value

    @staticmethod
    def _validate_password(value):
        if not isinstance(value, str) or not 8 <= len(value) <= 128:
            raise ValueError("密码长度必须为 8 至 128 个字符")
        return value

    @staticmethod
    def _derive(password, salt_hex, rounds):
        return hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            bytes.fromhex(salt_hex),
            int(rounds),
        ).hex()

    def _new_data(self, username, password):
        username = self._validate_username(username)
        password = self._validate_password(password)
        salt = secrets.token_hex(24)
        return {
            "version": 1,
            "username": username,
            "salt": salt,
            "password_hash": self._derive(password, salt, self.ROUNDS),
            "iterations": self.ROUNDS,
            "revision": secrets.token_hex(8),
            "updated_at": int(time.time()),
        }

    def _valid_data(self, data):
        return (
            isinstance(data, dict)
            and isinstance(data.get("username"), str)
            and isinstance(data.get("salt"), str)
            and isinstance(data.get("password_hash"), str)
            and int(data.get("iterations", 0)) >= 100000
            and isinstance(data.get("revision"), str)
        )

    def _persist_locked(self):
        directory = os.path.dirname(self.filename) or "."
        os.makedirs(directory, exist_ok=True)
        temporary = "%s.%s.%s.tmp" % (
            self.filename,
            os.getpid(),
            secrets.token_hex(4),
        )
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(self.data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, self.filename)

    def _load_or_create(self, username, password):
        with self.lock:
            try:
                with open(self.filename, "r", encoding="utf-8") as handle:
                    loaded = json.load(handle)
                if not self._valid_data(loaded):
                    raise ValueError("invalid auth file")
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
            self.data = self._new_data(username, password)
            self._persist_locked()

    def _verify_locked(self, username, password):
        if not hmac.compare_digest(str(username), self.data["username"]):
            return False
        candidate = self._derive(
            str(password),
            self.data["salt"],
            self.data["iterations"],
        )
        return hmac.compare_digest(candidate, self.data["password_hash"])

    def verify(self, username, password):
        with self.lock:
            return self._verify_locked(username, password)

    def username(self):
        with self.lock:
            return self.data["username"]

    def revision(self):
        with self.lock:
            return self.data["revision"]

    def realm(self):
        with self.lock:
            return "QNAP Monitoring " + self.data["revision"]

    def update(self, authenticated_username, current_password, new_username, new_password):
        with self.lock:
            if not self._verify_locked(authenticated_username, current_password):
                raise PermissionError("当前密码不正确")
            self.data = self._new_data(new_username, new_password)
            self._persist_locked()
            return self.data["username"]


AUTH = AuthStore(AUTH_FILE, INITIAL_AUTH_USER, INITIAL_AUTH_PASSWORD)
NATIVE_HOSTNAME = qnap_runtime.detect_qts_hostname(HOST_ROOT, CONFIG_ROOT, HOSTNAME)
DEFAULT_DISPLAY_NAME = HOSTNAME if HOSTNAME not in ("", "QNAP-NAS", "QNAP NAS") else NATIVE_HOSTNAME
SETTINGS = qnap_runtime.SettingsStore(SETTINGS_FILE, DEFAULT_DISPLAY_NAME)
SESSIONS = qnap_runtime.SessionManager(SESSION_SECRET_FILE, SESSION_COOKIE_NAME, SESSION_TTL_SECONDS)
LOGIN_LIMITER = qnap_runtime.LoginLimiter()


def read_text(path, binary=False):
    try:
        if binary:
            with open(path, "rb") as handle:
                return handle.read()
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except OSError:
        return b"" if binary else ""


def parse_number(text):
    match = re.search(r"-?[0-9]+(?:\.[0-9]+)?", text or "")
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def update_collector(name, status):
    snapshot = STATE.snapshot()
    collectors = snapshot.get("collectors", {})
    collectors[name] = status
    STATE.set_key("collectors", collectors)


def model_name():
    return qnap_runtime.detect_model(HOST_ROOT, SYS_ROOT, CONFIG_ROOT)


def host_name():
    return SETTINGS.display_name()


def cpu_snapshot():
    lines = read_text(os.path.join(PROC_ROOT, "stat")).splitlines()
    if not lines:
        raise RuntimeError("无法读取宿主机 /proc/stat")
    fields = lines[0].split()
    values = [int(value) for value in fields[1:9]]
    return sum(values), values[3]


def network_snapshot():
    path = os.path.join(PROC_ROOT, "1/net/dev")
    if not os.path.isfile(path):
        path = os.path.join(PROC_ROOT, "net/dev")
    result = {}
    for line in read_text(path).splitlines()[2:]:
        if ":" not in line:
            continue
        name, raw = line.split(":", 1)
        parts = raw.split()
        if len(parts) < 16:
            continue
        try:
            result[name.strip()] = (int(parts[0]), int(parts[8]))
        except ValueError:
            continue
    return result


def ignored_interface(name):
    return name == "lo" or name.startswith(("docker", "veth", "cni", "flannel", "lxcbr", "virbr", "br-"))


def primary_interface(network):
    route = os.path.join(PROC_ROOT, "1/net/route")
    if not os.path.isfile(route):
        route = os.path.join(PROC_ROOT, "net/route")
    candidates = []
    for index, line in enumerate(read_text(route).splitlines()):
        if index == 0:
            continue
        fields = line.split()
        if len(fields) < 8 or fields[1] != "00000000":
            continue
        try:
            metric = int(fields[6])
        except ValueError:
            metric = 2 ** 31
        if fields[0] in network and not ignored_interface(fields[0]):
            candidates.append((metric, fields[0]))
    if candidates:
        return sorted(candidates)[0][1]
    available = [name for name in network if not ignored_interface(name)]
    return sorted(available)[0] if available else ""


def find_arc_evictable():
    for path in (
        os.path.join(PROC_ROOT, "lpl/kstat/zfs/arcstats"),
        os.path.join(PROC_ROOT, "spl/kstat/zfs/arcstats"),
    ):
        text = read_text(path)
        if not text:
            continue
        for line in text.splitlines():
            fields = line.split()
            if len(fields) >= 3 and fields[0] == "evictable":
                try:
                    return int(fields[2])
                except ValueError:
                    return 0
    return 0


def memory_info():
    values = {}
    for line in read_text(os.path.join(PROC_ROOT, "meminfo")).splitlines():
        if ":" not in line:
            continue
        key, raw = line.split(":", 1)
        number = parse_number(raw)
        if number is not None:
            values[key] = int(number * 1024)
    total = values.get("MemTotal", 0)
    free = values.get("MemFree", 0)
    buffers = values.get("Buffers", 0)
    cached = values.get("Cached", 0)
    available = min(total, free + buffers + cached + find_arc_evictable())
    used = max(0, total - available)
    return {
        "total_bytes": total,
        "used_bytes": used,
        "available_bytes": available,
        "used_percent": (used * 100.0 / total) if total else 0,
    }


def volume_candidates():
    found = []
    for pattern in ("ZFS*_DATA", "CACHEDEV*_DATA"):
        found.extend(glob.glob(os.path.join(SHARE_ROOT, pattern)))
    smb = read_text(os.path.join(CONFIG_ROOT, "smb.conf"))
    for line in smb.splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip().lower() != "path":
            continue
        value = value.strip().strip('"')
        if not value.startswith("/share/"):
            continue
        component = value[len("/share/"):].split("/", 1)[0]
        if component.startswith(("ZFS", "CACHEDEV")) and component.endswith("_DATA"):
            found.append(os.path.join(SHARE_ROOT, component))
    return sorted(set(path for path in found if os.path.isdir(path)))


def storage_info():
    pools = []
    seen = set()
    for path in volume_candidates():
        try:
            stat = os.stat(path)
            vfs = os.statvfs(path)
        except OSError:
            continue
        total = vfs.f_frsize * vfs.f_blocks
        free = vfs.f_frsize * vfs.f_bavail
        key = (stat.st_dev, total)
        if key in seen:
            continue
        seen.add(key)
        pools.append({"name": os.path.basename(path), "total_bytes": total, "free_bytes": free})
    total = sum(item["total_bytes"] for item in pools)
    free = sum(item["free_bytes"] for item in pools)
    used = max(0, total - free)
    return {
        "total_bytes": total,
        "used_bytes": used,
        "free_bytes": free,
        "used_percent": (used * 100.0 / total) if total else 0,
        "pools": pools,
    }


def clean_command(raw, name):
    if raw:
        command = raw.replace(b"\x00", b" ").decode("utf-8", errors="replace").strip()
    else:
        command = "[" + name + "]"
    command = " ".join(command.split())
    command = SENSITIVE_RE.sub(lambda match: match.group(1) + match.group(2) + "***", command)
    if len(command) > COMMAND_LIMIT:
        command = command[: COMMAND_LIMIT - 1] + "…"
    return command


def load_users():
    result = {}
    for path in (os.path.join(CONFIG_ROOT, "passwd"), os.path.join(PROC_ROOT, "1/root/etc/passwd")):
        for line in read_text(path).splitlines():
            parts = line.split(":")
            if len(parts) < 4:
                continue
            try:
                result[int(parts[2])] = parts[0]
            except ValueError:
                continue
        if result:
            break
    return result


def process_snapshot():
    users = load_users()
    cpu_total, _ = cpu_snapshot()
    cpu_count = max(
        1,
        sum(
            1
            for line in read_text(os.path.join(PROC_ROOT, "stat")).splitlines()
            if re.match(r"^cpu[0-9]+\s", line)
        ),
    )
    memory_total = memory_info().get("total_bytes", 0)
    processes = {}
    try:
        entries = os.listdir(PROC_ROOT)
    except OSError:
        entries = []
    for pid in entries:
        if not pid.isdigit():
            continue
        stat_line = read_text(os.path.join(PROC_ROOT, pid, "stat")).strip()
        left = stat_line.find("(")
        right = stat_line.rfind(")")
        if left < 0 or right <= left:
            continue
        name = stat_line[left + 1:right]
        rest = stat_line[right + 2:].split()
        if len(rest) < 22:
            continue
        try:
            state = rest[0]
            ticks = int(rest[11]) + int(rest[12])
            start = int(rest[19])
        except (ValueError, IndexError):
            continue
        uid = 0
        rss = 0
        for line in read_text(os.path.join(PROC_ROOT, pid, "status")).splitlines():
            if line.startswith("Uid:"):
                try:
                    uid = int(line.split()[1])
                except (ValueError, IndexError):
                    pass
            elif line.startswith("VmRSS:"):
                try:
                    rss = int(line.split()[1]) * 1024
                except (ValueError, IndexError):
                    pass
        processes[pid] = {
            "pid": int(pid),
            "name": name,
            "state": STATE_NAMES.get(state, state),
            "ticks": ticks,
            "start": start,
            "rss_bytes": rss,
            "memory_percent": (rss * 100.0 / memory_total) if memory_total else 0,
            "user": users.get(uid, str(uid)),
            "command": clean_command(read_text(os.path.join(PROC_ROOT, pid, "cmdline"), binary=True), name),
        }
    return {"total": cpu_total, "cpus": cpu_count, "processes": processes}


def build_process_rows(old, current):
    delta_total = current["total"] - old["total"]
    if delta_total <= 0:
        return []
    rows = []
    for pid, item in current["processes"].items():
        previous = old["processes"].get(pid)
        cpu = 0.0
        if previous and previous["start"] == item["start"]:
            cpu = max(
                0.0,
                (item["ticks"] - previous["ticks"])
                / delta_total
                * current["cpus"]
                * 100.0,
            )
        row = dict(item)
        row.pop("ticks", None)
        row.pop("start", None)
        row["cpu_percent"] = min(cpu, current["cpus"] * 100.0)
        rows.append(row)
    rows.sort(key=lambda row: (row["cpu_percent"], row["rss_bytes"]), reverse=True)
    return rows[:TOP_N]


def run_command(command, timeout=5):
    try:
        result = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
            check=False,
        )
        return result.returncode, result.stdout.strip(), result.stderr.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, "", str(exc)


def snmp_get(oid):
    code, output, _ = run_command(
        ["snmpget", "-v", "2c", "-c", SNMP_COMMUNITY, "-Oqv", "-t", "2", "-r", "0", NAS_IP, oid],
        timeout=4,
    )
    return parse_number(output) if code == 0 else None


def snmp_walk(oid):
    code, output, _ = run_command(
        ["snmpwalk", "-v", "2c", "-c", SNMP_COMMUNITY, "-Oqv", "-t", "2", "-r", "0", NAS_IP, oid],
        timeout=6,
    )
    if code != 0:
        return []
    values = []
    for line in output.splitlines():
        value = parse_number(line)
        if value is not None:
            values.append(value)
    return values


def model_declared_fan_counts():
    counts = {"system": 0, "cpu": 0, "path": ""}
    candidates = (
        os.path.join(PROC_ROOT, "1/root/etc/model.conf"),
        os.path.join(PROC_ROOT, "1/root/etc/config/model.conf"),
        os.path.join(PROC_ROOT, "1/root/etc/default_config/model.conf"),
        os.path.join(PROC_ROOT, "1/root/etc/platform.conf"),
        os.path.join(PROC_ROOT, "1/root/etc/config/platform.conf"),
    )
    for filename in candidates:
        text = read_text(filename)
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


def scan_hwmon_fans():
    counts = model_declared_fan_counts()
    rows = []
    qnap8528_count = 0
    pattern = os.path.join(SYS_ROOT, "class", "hwmon", "hwmon*")
    for directory in sorted(glob.glob(pattern)):
        chip = read_text(os.path.join(directory, "name")).strip() or "hwmon"
        chip_key = re.sub(r"[^a-z0-9]+", "", chip.lower())
        is_qnap8528 = "qnap8528" in chip_key
        inputs = []
        for input_path in sorted(glob.glob(os.path.join(directory, "fan*_input"))):
            match = re.fullmatch(r"fan(\d+)_input", os.path.basename(input_path))
            if not match:
                continue
            rpm = parse_number(read_text(input_path))
            if rpm is None or rpm < 0 or rpm > 200000:
                continue
            channel_number = int(match.group(1))
            channel = "fan" + str(channel_number)
            label = read_text(os.path.join(directory, channel + "_label")).strip()
            inputs.append(
                {
                    "rpm": rpm,
                    "channel": channel,
                    "channel_number": channel_number,
                    "label": label,
                }
            )
        inputs.sort(key=lambda item: item["channel_number"])
        if not inputs:
            continue

        cpu_positions = set()
        system_positions = set()
        if is_qnap8528:
            total_declared = counts["system"] + counts["cpu"]
            if counts["cpu"] > 0 and len(inputs) >= total_declared:
                cpu_positions.update(range(counts["system"], total_declared))
            if counts["system"] > 0 and len(inputs) >= counts["system"]:
                system_positions.update(range(counts["system"]))

        cpu_sequence = 0
        for position, item in enumerate(inputs):
            label_key = item["label"].lower()
            if "cpu" in label_key or position in cpu_positions:
                fan_type = "cpu"
                cpu_sequence += 1
                name = "CPU 风扇" if cpu_sequence == 1 else "CPU 风扇 " + str(cpu_sequence)
                classification = "hwmon_label_cpu" if "cpu" in label_key else "qnap_model_declared_cpu"
            elif is_qnap8528 and position in system_positions:
                fan_type = "system"
                name = item["label"] or "QNAP EC 系统风扇 " + str(position + 1)
                classification = "qnap_model_declared_system"
            elif is_qnap8528:
                fan_type = "qnap_ec"
                name = item["label"] or "QNAP EC 风扇 " + str(position + 1) + "（未分类）"
                classification = "qnap8528_unclassified"
            else:
                fan_type = "cpu" if "cpu" in label_key else "system"
                name = item["label"] or chip + " " + item["channel"]
                classification = "generic_hwmon"

            source = "qnap8528_hwmon" if is_qnap8528 else "sysfs"
            if is_qnap8528:
                qnap8528_count += 1
            rows.append(
                {
                    "name": name,
                    "rpm": item["rpm"],
                    "source": source,
                    "type": fan_type,
                    "chip": chip,
                    "channel": item["channel"],
                    "classification": classification,
                }
            )

    return rows, {
        "qnap8528_hwmon_detected": qnap8528_count,
        "hwmon_fan_detected": len(rows),
        "model_system_fan_count": counts["system"],
        "model_cpu_fan_count": counts["cpu"],
        "model_config_path": counts["path"],
        "driver_install_attempted": False,
    }


def temperature_and_fans():
    cpu = snmp_get("1.3.6.1.4.1.24681.1.3.5.0")
    system = snmp_get("1.3.6.1.4.1.24681.1.3.6.0")
    disks = [value for value in snmp_walk("1.3.6.1.4.1.24681.1.3.11.1.3") if 0 <= value <= 150]
    fan_values = [value for value in snmp_walk("1.3.6.1.4.1.24681.1.3.15.1.3") if 0 <= value <= 200000]
    snmp_rows = [
        {
            "name": "系统风扇 " + str(index + 1),
            "rpm": value,
            "source": "snmp",
            "type": "system",
            "chip": "qnap-snmp",
            "channel": "fan" + str(index + 1),
            "classification": "qnap_snmp_system_table",
        }
        for index, value in enumerate(fan_values)
    ]

    hwmon_rows, diagnostics = scan_hwmon_fans()
    qnap8528_rows = [row for row in hwmon_rows if row.get("source") == "qnap8528_hwmon"]
    generic_rows = [row for row in hwmon_rows if row.get("source") != "qnap8528_hwmon"]
    hal_cpu_rows, hal_diagnostics = qnap_runtime.scan_hal_cpu_fans(
        HOST_ROOT,
        timeout=HAL_TIMEOUT,
        max_index=HAL_MAX_INDEX,
        cache_seconds=HAL_REFRESH_SECONDS,
    )

    fans = list(qnap8528_rows)
    qnap8528_has_cpu = any(row.get("type") == "cpu" for row in qnap8528_rows)
    qnap8528_has_system = any(row.get("type") == "system" for row in qnap8528_rows)
    if not qnap8528_has_cpu:
        fans.extend(hal_cpu_rows)
    if not qnap8528_has_system:
        fans.extend(snmp_rows)
    if not fans:
        fans.extend(generic_rows)

    unique = {}
    for fan in fans:
        key = (
            fan.get("type", ""),
            fan.get("source", ""),
            fan.get("chip", ""),
            fan.get("channel", ""),
            fan.get("name", ""),
        )
        unique[key] = fan
    fans = sorted(
        unique.values(),
        key=lambda item: (
            0 if item.get("type") == "cpu" else 1,
            {"qnap8528_hwmon": 0, "qnap_hal": 1, "snmp": 2, "sysfs": 3}.get(item.get("source"), 9),
            item.get("name", ""),
        ),
    )

    diagnostics.update(hal_diagnostics)
    diagnostics.update(
        {
            "source_priority": "qnap8528_hwmon > qnap_hal > snmp > sysfs",
            "snmp_system_detected": len(snmp_rows),
            "generic_hwmon_detected": len(generic_rows),
            "final_cpu_detected": sum(1 for row in fans if row.get("type") == "cpu"),
            "final_system_detected": sum(1 for row in fans if row.get("type") == "system"),
        }
    )
    return {
        "temperatures": {
            "cpu_celsius": cpu,
            "system_celsius": system,
            "disk_max_celsius": max(disks) if disks else None,
            "disks_celsius": disks,
        },
        "fans": fans,
        "fan_diagnostics": diagnostics,
    }


def supervisor_status():
    code, output, error = run_command(
        ["supervisorctl", "-c", SUPERVISOR_CONFIG, "status"],
        timeout=6,
    )
    services = {}
    if code != 0 and not output:
        return services, "lite", False, error or "Supervisor不可用"
    for line in output.splitlines():
        fields = line.split(None, 2)
        if len(fields) < 2:
            continue
        name = fields[0].split(":")[-1]
        if name in FULL_PROGRAMS:
            services[name] = fields[1]
    full_ready = all(services.get(name) == "RUNNING" for name in FULL_PROGRAMS)
    any_running = any(services.get(name) in ("RUNNING", "STARTING") for name in FULL_PROGRAMS)
    mode = "full" if full_ready else ("starting" if any_running else "lite")
    return services, mode, full_ready, ""


def wait_http(url, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                if response.status < 400:
                    return True
        except Exception:
            pass
        time.sleep(1)
    return False


def supervisor_action(action, name):
    code, output, error = run_command(
        ["supervisorctl", "-c", SUPERVISOR_CONFIG, action, name],
        timeout=45,
    )
    combined = (output + " " + error).lower()
    if code != 0 and not any(token in combined for token in ("already started", "not running")):
        raise RuntimeError((output or error or (action + " " + name + " failed")).strip())


def switch_mode(target):
    if not SWITCH_LOCK.acquire(blocking=False):
        return
    try:
        STATE.update(switching=True, switch_message="正在切换监控模式")
        if target == "full":
            for name in FULL_PROGRAMS:
                STATE.update(switch_message="正在启动 " + name)
                supervisor_action("start", name)
            STATE.update(switch_message="正在等待 Prometheus")
            if not wait_http("http://127.0.0.1:9090/-/ready", 60):
                raise RuntimeError("Prometheus启动超时")
            STATE.update(switch_message="正在等待 Grafana")
            if not wait_http("http://127.0.0.1:3001/api/health", 90):
                raise RuntimeError("Grafana启动超时")
            STATE.update(mode="full", full_ready=True, switching=False, switch_message="完整模式已就绪")
        else:
            for name in reversed(FULL_PROGRAMS):
                STATE.update(switch_message="正在停止 " + name)
                supervisor_action("stop", name)
            STATE.update(mode="lite", full_ready=False, switching=False, switch_message="已返回轻量模式")
    except Exception as exc:
        STATE.update(switching=False, switch_message="切换失败：" + str(exc))
    finally:
        SWITCH_LOCK.release()


def fixed_worker(name, interval, function):
    while True:
        started = time.monotonic()
        try:
            function()
            update_collector(name, "正常")
        except Exception as exc:
            update_collector(name, "异常：" + str(exc)[:120])
        elapsed = time.monotonic() - started
        time.sleep(max(0.2, interval - elapsed))


def realtime_worker():
    cpu_old = None
    net_old = None
    net_time = None
    while True:
        started = time.monotonic()
        try:
            current_cpu = cpu_snapshot()
            current_net = network_snapshot()
            interface = primary_interface(current_net)
            cpu_percent = None
            if cpu_old:
                delta_total = current_cpu[0] - cpu_old[0]
                delta_idle = current_cpu[1] - cpu_old[1]
                if delta_total > 0:
                    cpu_percent = max(0.0, min(100.0, (delta_total - delta_idle) * 100.0 / delta_total))
            network = {
                "interface": interface,
                "receive_bytes_per_second": 0,
                "transmit_bytes_per_second": 0,
            }
            if net_old and net_time and interface in current_net and interface in net_old:
                interval = max(0.001, started - net_time)
                network["receive_bytes_per_second"] = max(
                    0,
                    current_net[interface][0] - net_old[interface][0],
                ) / interval
                network["transmit_bytes_per_second"] = max(
                    0,
                    current_net[interface][1] - net_old[interface][1],
                ) / interval
            cpu_old = current_cpu
            net_old = current_net
            net_time = started
            uptime = parse_number(read_text(os.path.join(PROC_ROOT, "uptime"))) or 0
            STATE.update(cpu_percent=cpu_percent, network=network, uptime_seconds=uptime)
            update_collector("realtime", "正常")
        except Exception as exc:
            update_collector("realtime", "异常：" + str(exc)[:120])
        time.sleep(max(0.2, 2 - (time.monotonic() - started)))


def memory_worker():
    STATE.set_key("memory", memory_info())


def storage_worker():
    storage = storage_info()
    STATE.set_key("storage", storage)
    if not storage.get("total_bytes"):
        raise RuntimeError("未识别到QNAP数据卷")


def thermal_worker():
    thermal = temperature_and_fans()
    STATE.set_key("temperatures", thermal["temperatures"])
    STATE.set_key("fans", thermal["fans"])
    STATE.set_key("fan_diagnostics", thermal.get("fan_diagnostics", {}))
    if thermal["temperatures"].get("system_celsius") is None and not thermal["fans"]:
        raise RuntimeError("SNMP温度和风扇暂不可用")


def process_worker_loop():
    previous = None
    while True:
        started = time.monotonic()
        try:
            current = process_snapshot()
            if previous is not None:
                STATE.set_key("processes", build_process_rows(previous, current))
            previous = current
            update_collector("process", "正常")
        except Exception as exc:
            update_collector("process", "异常：" + str(exc)[:120])
        time.sleep(max(0.2, 10 - (time.monotonic() - started)))


def supervisor_worker():
    services, mode, full_ready, error = supervisor_status()
    STATE.set_key("services", services)
    snapshot = STATE.snapshot()
    if not snapshot.get("switching"):
        STATE.update(
            mode=mode,
            full_ready=full_ready,
            switch_message=error or ("完整模式运行中" if mode == "full" else "轻量模式运行中"),
        )
    if error:
        raise RuntimeError(error)


def start_collectors():
    STATE.update(hostname=host_name(), model=model_name())
    workers = (
        (realtime_worker, (), "lite-realtime"),
        (process_worker_loop, (), "lite-process"),
        (fixed_worker, ("memory", 5, memory_worker), "lite-memory"),
        (fixed_worker, ("storage", 30, storage_worker), "lite-storage"),
        (fixed_worker, ("temperature_fan", 10, thermal_worker), "lite-thermal"),
        (fixed_worker, ("supervisor", 3, supervisor_worker), "lite-supervisor"),
    )
    for target, args, name in workers:
        threading.Thread(target=target, args=args, name=name, daemon=True).start()


class Server(ThreadingHTTPServer):
    daemon_threads = True


class Handler(BaseHTTPRequestHandler):
    server_version = "QNAPLite/8.18.2"
    protocol_version = "HTTP/1.1"

    def route_path(self):
        return self.path.split("?", 1)[0]

    def client_ip(self):
        forwarded = self.headers.get("X-Forwarded-For", "").split(",", 1)[0].strip()
        if forwarded:
            return forwarded
        return self.client_address[0] if self.client_address else "unknown"

    def is_secure(self):
        return self.headers.get("X-Forwarded-Proto", "http").split(",", 1)[0].strip().lower() == "https"

    def authenticated(self):
        self.auth_user = ""
        token = SESSIONS.extract(self.headers.get("Cookie", ""))
        payload = SESSIONS.verify(token, AUTH.username(), AUTH.revision())
        if payload:
            self.auth_user = AUTH.username()
            return True

        # Do not fall back to browser Basic Authentication. This guarantees
        # that phones and embedded WebViews always use the dedicated login page
        # instead of an authentication popup or downloaded error document.
        return False

    def require_auth(self, api=False):
        if self.authenticated():
            return True
        if api:
            self.send_json(401, {"error": "未登录或会话已过期", "login": "/login"})
        else:
            next_path = self.path if self.path.startswith("/") else "/"
            self.redirect("/login?next=" + urllib.parse.quote(next_path, safe="/?:=&%"))
        return False

    def common_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Frame-Options", "SAMEORIGIN")

    def send_json(self, status, data, extra_headers=None):
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.common_headers()
        for key, value in (extra_headers or []):
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def send_html(self, filename):
        payload = read_text(filename).encode("utf-8")
        if not payload:
            self.send_json(500, {"error": "页面文件缺失"})
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.common_headers()
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; frame-src 'self'; connect-src 'self' ws: wss:",
        )
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def redirect(self, location, status=302, extra_headers=None):
        self.send_response(status)
        self.send_header("Location", location)
        self.common_headers()
        for key, value in (extra_headers or []):
            self.send_header(key, value)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def read_json_body(self, maximum=16384):
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError:
            raise ValueError("无效的请求长度")
        if length <= 0 or length > maximum:
            raise ValueError("请求内容为空或过大")
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:
            raise ValueError("请求内容不是有效 JSON")
        if not isinstance(data, dict):
            raise ValueError("请求内容必须是对象")
        return data

    def is_grafana_path(self):
        path = self.route_path()
        return path == GRAFANA_PREFIX or path.startswith(GRAFANA_PREFIX + "/")

    def redirect_grafana_slash(self):
        if self.route_path() != GRAFANA_PREFIX:
            return False
        suffix = ""
        if "?" in self.path:
            suffix = "?" + self.path.split("?", 1)[1]
        self.redirect(GRAFANA_PREFIX + "/" + suffix)
        return True

    def rewrite_location(self, value):
        internal_origins = (
            "http://127.0.0.1:%s" % GRAFANA_PORT,
            "http://localhost:%s" % GRAFANA_PORT,
        )
        for origin in internal_origins:
            if value.startswith(origin):
                value = value[len(origin):] or GRAFANA_PREFIX + "/"
                break
        if value.startswith("/") and not value.startswith(GRAFANA_PREFIX + "/"):
            value = GRAFANA_PREFIX + value
        return value

    def proxy_grafana(self):
        if not self.require_auth(api=False):
            return
        if self.redirect_grafana_slash():
            return
        state = STATE.snapshot()
        if not state.get("full_ready"):
            self.send_json(503, {"error": "Full模式尚未就绪"})
            return

        if self.headers.get("Upgrade", "").lower() == "websocket":
            error = qnap_runtime.tunnel_websocket(
                self,
                GRAFANA_HOST,
                GRAFANA_PORT,
                self.auth_user,
                GRAFANA_PREFIX,
            )
            if error and not self.close_connection:
                self.send_json(502, {"error": "Grafana WebSocket代理失败：" + error})
            return

        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError:
            self.send_json(400, {"error": "无效的Content-Length"})
            return
        body = self.rfile.read(length) if length > 0 else None

        forwarded = {}
        for key, value in self.headers.items():
            lower = key.lower()
            if lower in HOP_BY_HOP_HEADERS or lower in (
                "authorization",
                "cookie",
                "host",
                "content-length",
                "x-webauth-user",
            ):
                continue
            forwarded[key] = value
        original_host = self.headers.get("Host", "")
        client_ip = self.client_address[0] if self.client_address else ""
        forwarded["Host"] = original_host
        forwarded["X-Forwarded-Host"] = original_host
        forwarded["X-Forwarded-Proto"] = self.headers.get("X-Forwarded-Proto", "http")
        forwarded["X-Forwarded-Prefix"] = GRAFANA_PREFIX
        forwarded["X-WEBAUTH-USER"] = self.auth_user
        previous_for = self.headers.get("X-Forwarded-For", "").strip()
        forwarded["X-Forwarded-For"] = ", ".join(
            value for value in (previous_for, client_ip) if value
        )
        if body is not None:
            forwarded["Content-Length"] = str(len(body))

        connection = http.client.HTTPConnection(GRAFANA_HOST, GRAFANA_PORT, timeout=60)
        try:
            connection.request(self.command, self.path, body=body, headers=forwarded)
            response = connection.getresponse()
            payload = response.read()
            self.send_response(response.status, response.reason)
            for key, value in response.getheaders():
                lower = key.lower()
                if lower in HOP_BY_HOP_HEADERS or lower in ("content-length", "x-frame-options"):
                    continue
                if lower == "location":
                    value = self.rewrite_location(value)
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload)
        except Exception as exc:
            self.send_json(502, {"error": "Grafana代理失败：" + str(exc)[:180]})
        finally:
            connection.close()

    def login(self):
        ip = self.client_ip()
        retry = LOGIN_LIMITER.retry_after(ip)
        if retry:
            self.send_json(
                429,
                {"error": "登录失败次数过多，请在 %s 秒后重试" % retry},
                [("Retry-After", str(retry))],
            )
            return
        try:
            data = self.read_json_body()
            username = str(data.get("username", ""))
            password = str(data.get("password", ""))
        except ValueError as exc:
            self.send_json(400, {"error": str(exc)})
            return
        if not AUTH.verify(username, password):
            blocked = LOGIN_LIMITER.fail(ip)
            print("QNAP login failed; ip=%s; blocked=%s" % (ip, bool(blocked)), flush=True)
            self.send_json(401, {"error": "用户名或密码错误"})
            return
        LOGIN_LIMITER.success(ip)
        token = SESSIONS.issue(AUTH.username(), AUTH.revision())
        cookie = SESSIONS.cookie_header(token, secure=self.is_secure())
        print("QNAP login succeeded; ip=%s; user=%s" % (ip, AUTH.username()), flush=True)
        self.send_json(
            200,
            {"ok": True, "username": AUTH.username()},
            [("Set-Cookie", cookie)],
        )

    def do_GET(self):
        path = self.route_path()
        if path in ("/api/health", "/api/health/"):
            state = STATE.snapshot()
            self.send_json(
                200,
                {
                    "ok": True,
                    "mode": state.get("mode"),
                    "full_ready": state.get("full_ready"),
                    "switching": state.get("switching"),
                    "version": VERSION,
                },
            )
            return
        if path in ("/login", "/login.html"):
            if self.authenticated():
                self.redirect("/")
            else:
                self.send_html(LOGIN_HTML_PATH)
            return
        if path in ("/api/session", "/api/session/"):
            authenticated = self.authenticated()
            self.send_json(
                200,
                {"authenticated": authenticated, "username": self.auth_user if authenticated else ""},
            )
            return
        if self.is_grafana_path():
            self.proxy_grafana()
            return
        if path in ("/", "/index.html"):
            if not self.require_auth(api=False):
                return
            self.send_html(HTML_PATH)
            return
        if not self.require_auth(api=True):
            return
        if path in ("/api/status", "/api/status/", "/api/metrics/current", "/api/metrics/current/"):
            snapshot = STATE.snapshot()
            snapshot["hostname"] = SETTINGS.display_name()
            snapshot["nas_ip"] = NAS_IP
            self.send_json(200, snapshot)
            return
        if path in ("/api/account", "/api/account/"):
            self.send_json(200, {"username": AUTH.username()})
            return
        if path in ("/api/settings", "/api/settings/"):
            settings = SETTINGS.snapshot()
            settings.update({"model": model_name(), "nas_ip": NAS_IP})
            self.send_json(200, settings)
            return
        self.send_json(404, {"error": "not found"})

    def do_HEAD(self):
        self.do_GET()

    def do_POST(self):
        path = self.route_path()
        if path in ("/api/login", "/api/login/"):
            self.login()
            return
        if path in ("/api/logout", "/api/logout/"):
            print("QNAP logout; ip=%s" % self.client_ip(), flush=True)
            self.send_json(
                200,
                {"ok": True},
                [("Set-Cookie", SESSIONS.clear_cookie_header(secure=self.is_secure()))],
            )
            return
        if self.is_grafana_path():
            self.proxy_grafana()
            return
        if not self.require_auth(api=True):
            return
        if path in ("/api/account", "/api/account/"):
            try:
                data = self.read_json_body()
                username = AUTH.update(
                    self.auth_user,
                    str(data.get("current_password", "")),
                    str(data.get("new_username", "")),
                    str(data.get("new_password", "")),
                )
            except PermissionError as exc:
                self.send_json(403, {"error": str(exc)})
                return
            except ValueError as exc:
                self.send_json(400, {"error": str(exc)})
                return
            print("QNAP account updated; ip=%s; user=%s" % (self.client_ip(), username), flush=True)
            self.send_json(
                200,
                {"ok": True, "username": username, "message": "账户已更新，请重新登录"},
                [("Set-Cookie", SESSIONS.clear_cookie_header(secure=self.is_secure()))],
            )
            return
        if path in ("/api/settings", "/api/settings/"):
            try:
                data = self.read_json_body()
                settings = SETTINGS.update(data.get("display_name", ""))
            except ValueError as exc:
                self.send_json(400, {"error": str(exc)})
                return
            STATE.update(hostname=settings["display_name"])
            self.send_json(200, settings)
            return
        if path not in ("/api/mode/full", "/api/mode/lite"):
            self.send_json(404, {"error": "not found"})
            return
        target = path.rsplit("/", 1)[-1]
        state = STATE.snapshot()
        if state.get("switching"):
            self.send_json(409, {"error": "已有模式切换任务正在执行"})
            return
        threading.Thread(
            target=switch_mode,
            args=(target,),
            name="mode-switch-" + target,
            daemon=True,
        ).start()
        self.send_json(202, {"ok": True, "message": "模式切换请求已提交"})

    def do_PUT(self):
        if self.is_grafana_path():
            self.proxy_grafana()
            return
        self.send_json(404, {"error": "not found"})

    def do_PATCH(self):
        if self.is_grafana_path():
            self.proxy_grafana()
            return
        self.send_json(404, {"error": "not found"})

    def do_DELETE(self):
        if self.is_grafana_path():
            self.proxy_grafana()
            return
        self.send_json(404, {"error": "not found"})

    def do_OPTIONS(self):
        self.send_response(204)
        self.common_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, format_string, *args):
        return

def main():
    start_collectors()
    print(
        "QNAP Lite control listening on :%s; default mode=lite; version=%s" % (PORT, VERSION),
        flush=True,
    )
    Server(("0.0.0.0", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
