#!/usr/bin/env python3
import base64
import glob
import hmac
import http.client
import json
import os
import re
import subprocess
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERSION = os.environ.get("QNAP_MONITORING_VERSION", "8.18-test")
HOSTNAME = os.environ.get("QNAP_HOSTNAME", "QNAP-NAS")
NAS_IP = os.environ.get("NAS_IP", "192.168.50.1")
SNMP_COMMUNITY = os.environ.get("SNMP_COMMUNITY", "public")
CONTROL_USER = os.environ.get("QNAP_CONTROL_USER", "qnap")
CONTROL_PASSWORD = os.environ.get("QNAP_CONTROL_PASSWORD", "qnap1234")
PORT = int(os.environ.get("QNAP_CONTROL_PORT", "3000"))
GRAFANA_HOST = os.environ.get("QNAP_GRAFANA_HOST", "127.0.0.1")
GRAFANA_PORT = int(os.environ.get("QNAP_GRAFANA_PORT", "3001"))
GRAFANA_PREFIX = "/grafana"
PROC_ROOT = os.environ.get("QNAP_REALTIME_PROC_ROOT", "/host-proc")
SYS_ROOT = os.environ.get("QNAP_REALTIME_SYS_ROOT", "/host-sys")
CONFIG_ROOT = os.environ.get("QNAP_REALTIME_CONFIG_ROOT", "/host-etc-config")
SHARE_ROOT = os.environ.get("QNAP_HOST_SHARE_ROOT", "/share")
SUPERVISOR_CONFIG = os.environ.get("QNAP_SUPERVISOR_CONFIG", "/etc/supervisord.conf")
HTML_PATH = os.environ.get("QNAP_LITE_HTML", "/opt/qnap-lite/index.html")
TOP_N = min(20, max(5, int(os.environ.get("QNAP_LITE_PROCESS_TOP_N", "8"))))
COMMAND_LIMIT = min(300, max(80, int(os.environ.get("QNAP_PROCESS_COMMAND_LIMIT", "100"))))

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
            "uptime_seconds": 0,
            "cpu_percent": None,
            "memory": {},
            "network": {},
            "storage": {},
            "temperatures": {},
            "fans": [],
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
    path = os.path.join(CONFIG_ROOT, "uLinux.conf")
    for line in read_text(path).splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip().lower() in ("display_model", "model", "model_name"):
            value = value.strip().strip('"')
            if value:
                return value
    dmi = os.path.join(PROC_ROOT, "1/root/sys/class/dmi/id/product_name")
    return read_text(dmi).strip() or "QNAP NAS"


def host_name():
    value = read_text(os.path.join(PROC_ROOT, "sys/kernel/hostname")).strip()
    return value or HOSTNAME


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


def temperature_and_fans():
    cpu = snmp_get("1.3.6.1.4.1.24681.1.3.5.0")
    system = snmp_get("1.3.6.1.4.1.24681.1.3.6.0")
    disks = [value for value in snmp_walk("1.3.6.1.4.1.24681.1.3.11.1.3") if 0 <= value <= 150]
    fan_values = [value for value in snmp_walk("1.3.6.1.4.1.24681.1.3.15.1.3") if 0 <= value <= 200000]
    fans = [
        {"name": "系统风扇 " + str(index + 1), "rpm": value, "source": "snmp"}
        for index, value in enumerate(fan_values)
    ]
    if not fans:
        for path in sorted(glob.glob(os.path.join(SYS_ROOT, "class/hwmon/hwmon*/fan*_input"))):
            value = parse_number(read_text(path))
            if value is not None and 0 <= value <= 200000:
                fans.append(
                    {
                        "name": os.path.basename(path).replace("_input", ""),
                        "rpm": value,
                        "source": "sysfs",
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
    server_version = "QNAPLite/8.18"
    protocol_version = "HTTP/1.1"

    def authenticated(self):
        header = self.headers.get("Authorization", "")
        if not header.startswith("Basic "):
            return False
        try:
            raw = base64.b64decode(header[6:]).decode("utf-8")
        except Exception:
            return False
        expected = CONTROL_USER + ":" + CONTROL_PASSWORD
        return hmac.compare_digest(raw, expected)

    def require_auth(self):
        if self.authenticated():
            return True
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="QNAP Monitoring"')
        self.send_header("Content-Length", "0")
        self.end_headers()
        return False

    def send_json(self, status, data):
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def is_grafana_path(self):
        path = self.path.split("?", 1)[0]
        return path == GRAFANA_PREFIX or path.startswith(GRAFANA_PREFIX + "/")

    def redirect_grafana_slash(self):
        if self.path.split("?", 1)[0] != GRAFANA_PREFIX:
            return False
        suffix = ""
        if "?" in self.path:
            suffix = "?" + self.path.split("?", 1)[1]
        self.send_response(302)
        self.send_header("Location", GRAFANA_PREFIX + "/" + suffix)
        self.send_header("Content-Length", "0")
        self.end_headers()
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
        if not self.require_auth():
            return
        if self.redirect_grafana_slash():
            return

        state = STATE.snapshot()
        if not state.get("full_ready"):
            self.send_json(503, {"error": "Full模式尚未就绪"})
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
                "host",
                "content-length",
            ):
                continue
            forwarded[key] = value

        original_host = self.headers.get("Host", "")
        client_ip = self.client_address[0] if self.client_address else ""
        forwarded["Host"] = original_host
        forwarded["X-Forwarded-Host"] = original_host
        forwarded["X-Forwarded-Proto"] = self.headers.get("X-Forwarded-Proto", "http")
        forwarded["X-Forwarded-Prefix"] = GRAFANA_PREFIX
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
                if lower in HOP_BY_HOP_HEADERS or lower in (
                    "content-length",
                    "x-frame-options",
                ):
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

    def serve_index(self):
        payload = read_text(HTML_PATH).encode("utf-8")
        if not payload:
            self.send_json(500, {"error": "Lite页面文件缺失"})
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def do_GET(self):
        if self.path in ("/api/health", "/api/health/"):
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
        if self.is_grafana_path():
            self.proxy_grafana()
            return
        if not self.require_auth():
            return
        if self.path in ("/", "/index.html"):
            self.serve_index()
            return
        if self.path in ("/api/status", "/api/status/", "/api/metrics/current", "/api/metrics/current/"):
            self.send_json(200, STATE.snapshot())
            return
        self.send_json(404, {"error": "not found"})

    def do_HEAD(self):
        if self.is_grafana_path():
            self.proxy_grafana()
            return
        if self.path in ("/", "/index.html"):
            if not self.require_auth():
                return
            self.serve_index()
            return
        self.do_GET()

    def do_POST(self):
        if self.is_grafana_path():
            self.proxy_grafana()
            return
        if not self.require_auth():
            return
        if self.path not in ("/api/mode/full", "/api/mode/lite"):
            self.send_json(404, {"error": "not found"})
            return
        target = self.path.rsplit("/", 1)[-1]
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
        if self.is_grafana_path():
            self.proxy_grafana()
            return
        self.send_response(204)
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
