#!/usr/bin/env python3
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PROC_ROOT = os.environ.get("QNAP_REALTIME_PROC_ROOT", "/host-proc")
SYS_ROOT = os.environ.get("QNAP_REALTIME_SYS_ROOT", "/host-sys")
CONFIG_ROOT = os.environ.get("QNAP_REALTIME_CONFIG_ROOT", "/host-etc-config")
HOSTNAME = os.environ.get("QNAP_HOSTNAME", "QNAP-NAS")
PORT = int(os.environ.get("QNAP_REALTIME_EXPORTER_PORT", "9277"))
EXPORTER_VERSION = os.environ.get("QNAP_REALTIME_EXPORTER_VERSION", "8.16")

CPU_STAT = os.path.join(PROC_ROOT, "stat")
UPTIME_FILE = os.path.join(PROC_ROOT, "uptime")
LOADAVG_FILE = os.path.join(PROC_ROOT, "loadavg")
HOSTNAME_FILE = os.path.join(PROC_ROOT, "sys/kernel/hostname")
NET_DEV_CANDIDATES = [
    os.path.join(PROC_ROOT, "1/net/dev"),
    os.path.join(PROC_ROOT, "net/dev"),
]
ROUTE4_CANDIDATES = [
    os.path.join(PROC_ROOT, "1/net/route"),
    os.path.join(PROC_ROOT, "net/route"),
]
ROUTE6_CANDIDATES = [
    os.path.join(PROC_ROOT, "1/net/ipv6_route"),
    os.path.join(PROC_ROOT, "net/ipv6_route"),
]

state_lock = threading.Lock()
previous = None
cached_payload = ""
last_prometheus_scrape_monotonic = 0.0
last_success_timestamp = 0.0


def read_text(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except OSError:
        return ""


def first_readable(paths):
    for path in paths:
        if os.path.isfile(path) and os.access(path, os.R_OK):
            return path
    return paths[-1]


def prom_escape(value):
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def parse_cpu():
    result = {}
    for line in read_text(CPU_STAT).splitlines():
        if not re.match(r"^cpu(?:[0-9]+)?\s", line):
            continue
        fields = line.split()
        values = []
        for raw in fields[1:9]:
            try:
                values.append(int(raw))
            except ValueError:
                values.append(0)
        while len(values) < 8:
            values.append(0)
        result[fields[0]] = values
    if "cpu" not in result:
        raise RuntimeError("host /proc/stat is unavailable")
    return result


def parse_network():
    path = first_readable(NET_DEV_CANDIDATES)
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
    return result, ("host_pid1" if "/1/net/dev" in path else "host_proc")


def default_route_interface(network):
    route4 = first_readable(ROUTE4_CANDIDATES)
    candidates = []
    for index, line in enumerate(read_text(route4).splitlines()):
        if index == 0:
            continue
        fields = line.split()
        if len(fields) < 8 or fields[1] != "00000000":
            continue
        try:
            metric = int(fields[6])
        except ValueError:
            metric = 2 ** 31
        candidates.append((metric, fields[0]))
    for _, interface in sorted(candidates):
        if interface in network and not ignored_interface(interface):
            return interface

    route6 = first_readable(ROUTE6_CANDIDATES)
    for line in read_text(route6).splitlines():
        fields = line.split()
        if len(fields) >= 10 and fields[0] == "0" * 32 and fields[1] == "00":
            interface = fields[-1]
            if interface in network and not ignored_interface(interface):
                return interface

    # No default route: use one active adapter, but never sum or promote interfaces.
    priorities = {"qnap_switch": 1, "bond": 2, "bridge": 3, "vlan": 4, "physical": 5, "virtual": 8}
    choices = []
    for interface in network:
        if ignored_interface(interface):
            continue
        state = interface_state(interface)
        if state not in ("up", "unknown"):
            continue
        kind = interface_type(interface)
        choices.append((priorities.get(kind, 9), interface))
    return sorted(choices)[0][1] if choices else ""


def ignored_interface(interface):
    return interface == "lo" or interface.startswith(("docker", "veth", "cni", "flannel", "lxcbr", "virbr", "br-"))


def interface_path(interface):
    return os.path.join(SYS_ROOT, "class/net", interface)


def interface_state(interface):
    value = read_text(os.path.join(interface_path(interface), "operstate")).strip()
    return value or "unknown"


def interface_alias(interface):
    value = read_text(os.path.join(interface_path(interface), "ifalias")).strip()
    return value or interface


def interface_speed(interface):
    value = read_text(os.path.join(interface_path(interface), "speed")).strip()
    try:
        parsed = int(value)
        return parsed if parsed >= 0 else 0
    except ValueError:
        return 0


def interface_type(interface):
    path = interface_path(interface)
    if os.path.isdir(os.path.join(path, "bonding")) or interface.startswith(("bond", "trunk")):
        return "bond"
    if os.path.isdir(os.path.join(path, "bridge")):
        return "qnap_switch" if interface.startswith(("qvs", "vswitch")) else "bridge"
    if "." in interface or os.path.isfile(os.path.join(PROC_ROOT, "1/net/vlan", interface)):
        return "vlan"
    if os.path.exists(os.path.join(path, "device")):
        return "physical"
    return "virtual"


def model_name():
    config = os.path.join(CONFIG_ROOT, "uLinux.conf")
    for line in read_text(config).splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip().lower() in ("display_model", "model", "model_name"):
            value = value.strip().strip('"')
            if value:
                return value
    dmi = os.path.join(PROC_ROOT, "1/root/sys/class/dmi/id/product_name")
    return read_text(dmi).strip() or "QNAP NAS"


def snapshot():
    network, namespace_source = parse_network()
    return {
        "monotonic": time.monotonic(),
        "wall": time.time(),
        "cpu": parse_cpu(),
        "network": network,
        "namespace_source": namespace_source,
        "primary": default_route_interface(network),
    }


def cpu_lines(old, current):
    lines = []
    for key, values in current["cpu"].items():
        previous_values = old["cpu"].get(key)
        if previous_values is None:
            continue
        delta = [max(0, values[index] - previous_values[index]) for index in range(8)]
        total = sum(delta)
        if total <= 0:
            continue
        user = (delta[0] + delta[1]) * 100.0 / total
        system = delta[2] * 100.0 / total
        idle = delta[3] * 100.0 / total
        iowait = delta[4] * 100.0 / total
        irq = delta[5] * 100.0 / total
        softirq = delta[6] * 100.0 / total
        steal = delta[7] * 100.0 / total
        usage = (total - delta[3]) * 100.0 / total
        active = (total - delta[3] - delta[4]) * 100.0 / total
        cpu = "total" if key == "cpu" else key[3:]
        labels = f'{{cpu="{prom_escape(cpu)}",source="proc"}}'
        values_map = {
            "usage_percent": usage,
            "active_percent": active,
            "user_percent": user,
            "system_percent": system,
            "iowait_percent": iowait,
            "irq_percent": irq,
            "softirq_percent": softirq,
            "steal_percent": steal,
            "idle_percent": idle,
        }
        for suffix, value in values_map.items():
            lines.append(f"qnap_host_cpu_{suffix}{labels} {value:.6f}")
    return lines


def network_lines(old, current, interval):
    interface = current["primary"]
    namespace = current["namespace_source"]
    if not interface or interface not in current["network"]:
        return [
            f'qnap_host_network_primary_receive_bytes_per_second{{interface="none",source="proc",namespace_source="{prom_escape(namespace)}"}} 0',
            f'qnap_host_network_primary_transmit_bytes_per_second{{interface="none",source="proc",namespace_source="{prom_escape(namespace)}"}} 0',
            f'qnap_host_network_primary_receive_bytes_total{{interface="none",source="proc",namespace_source="{prom_escape(namespace)}"}} 0',
            f'qnap_host_network_primary_transmit_bytes_total{{interface="none",source="proc",namespace_source="{prom_escape(namespace)}"}} 0',
            f'qnap_host_network_primary_counter_available{{interface="none",source="proc",namespace_source="{prom_escape(namespace)}"}} 0',
            f'qnap_host_network_primary_sample_interval_seconds{{interface="none",source="proc",namespace_source="{prom_escape(namespace)}"}} {interval:.6f}',
            f'qnap_host_network_summary_collector_up{{selection="default_route",namespace_source="{prom_escape(namespace)}",primary_interface="none"}} 0',
        ]

    rx, tx = current["network"][interface]
    old_interface = old.get("primary", "")
    old_values = old["network"].get(interface) if old_interface == interface else None
    if old_values is None:
        rx_rate = tx_rate = 0.0
    else:
        old_rx, old_tx = old_values
        rx_rate = max(0, rx - old_rx) / interval
        tx_rate = max(0, tx - old_tx) / interval
    state = interface_state(interface)
    alias = interface_alias(interface)
    kind = interface_type(interface)
    speed = interface_speed(interface)
    link = 1 if state == "up" else 0
    base = (
        f'{{interface="{prom_escape(interface)}",source="proc",'
        f'namespace_source="{prom_escape(namespace)}"}}'
    )
    info = (
        f'{{interface="{prom_escape(interface)}",alias="{prom_escape(alias)}",'
        f'interface_type="{prom_escape(kind)}",link_state="{prom_escape(state)}"}}'
    )
    summary = (
        f'{{selection="default_route",namespace_source="{prom_escape(namespace)}",'
        f'primary_interface="{prom_escape(interface)}"}}'
    )
    return [
        f"qnap_host_network_primary_receive_bytes_per_second{base} {rx_rate:.6f}",
        f"qnap_host_network_primary_transmit_bytes_per_second{base} {tx_rate:.6f}",
        f"qnap_host_network_primary_receive_bytes_total{base} {rx}",
        f"qnap_host_network_primary_transmit_bytes_total{base} {tx}",
        f"qnap_host_network_primary_counter_available{base} 1",
        f"qnap_host_network_primary_sample_interval_seconds{base} {interval:.6f}",
        f"qnap_host_network_primary_link_up{base} {link}",
        f"qnap_host_network_primary_speed_mbps{base} {speed}",
        f"qnap_host_network_primary_info{info} 1",
        f"qnap_host_network_summary_collector_up{summary} 1",
        f"qnap_host_network_summary_sample_interval_seconds{summary} {interval:.6f}",
    ]


def system_lines():
    uptime_fields = read_text(UPTIME_FILE).split()
    load_fields = read_text(LOADAVG_FILE).split()
    uptime = float(uptime_fields[0]) if uptime_fields else 0.0
    load1 = float(load_fields[0]) if len(load_fields) > 0 else 0.0
    load5 = float(load_fields[1]) if len(load_fields) > 1 else 0.0
    load15 = float(load_fields[2]) if len(load_fields) > 2 else 0.0
    hostname = read_text(HOSTNAME_FILE).strip() or HOSTNAME
    return [
        f'qnap_host_system_uptime_seconds{{source="proc"}} {uptime:.2f}',
        f'qnap_host_system_load1{{source="proc"}} {load1}',
        f'qnap_host_system_load5{{source="proc"}} {load5}',
        f'qnap_host_system_load15{{source="proc"}} {load15}',
        f'qnap_host_system_info{{source="host_files",hostname="{prom_escape(hostname)}",model="{prom_escape(model_name())}"}} 1',
    ]


def build_payload(old, current):
    interval = current["monotonic"] - old["monotonic"]
    if interval <= 0 or interval > 300:
        interval = 0.001
    lines = [
        "# HELP qnap_realtime_exporter_build_info Realtime exporter build information.",
        "# TYPE qnap_realtime_exporter_build_info gauge",
        f'qnap_realtime_exporter_build_info{{version="{prom_escape(EXPORTER_VERSION)}"}} 1',
        "# HELP qnap_realtime_exporter_last_success_timestamp_seconds Unix timestamp of the most recent successful collection.",
        "# TYPE qnap_realtime_exporter_last_success_timestamp_seconds gauge",
        f"qnap_realtime_exporter_last_success_timestamp_seconds {current['wall']:.6f}",
        "# HELP qnap_realtime_collector_up Realtime collector status.",
        "# TYPE qnap_realtime_collector_up gauge",
        "qnap_realtime_collector_up 1",
        "# HELP qnap_host_network_primary_counter_available Primary interface raw cumulative byte counters are available.",
        "# TYPE qnap_host_network_primary_counter_available gauge",
        "# HELP qnap_realtime_effective_scrape_interval_seconds Actual interval between Prometheus scrapes.",
        "# TYPE qnap_realtime_effective_scrape_interval_seconds gauge",
        f"qnap_realtime_effective_scrape_interval_seconds {interval:.6f}",
        "# HELP qnap_realtime_sample_timestamp_seconds Host snapshot wall-clock timestamp.",
        "# TYPE qnap_realtime_sample_timestamp_seconds gauge",
        f"qnap_realtime_sample_timestamp_seconds {current['wall']:.6f}",
    ]
    lines.extend(system_lines())
    lines.extend(cpu_lines(old, current))
    lines.extend(network_lines(old, current, interval))
    return "\n".join(lines) + "\n"


def refresh_for_prometheus():
    global previous, cached_payload, last_prometheus_scrape_monotonic, last_success_timestamp
    current = snapshot()
    if previous is None:
        previous = current
        time.sleep(0.05)
        current = snapshot()
    cached_payload = build_payload(previous, current)
    previous = current
    last_prometheus_scrape_monotonic = current["monotonic"]
    last_success_timestamp = current["wall"]
    return cached_payload


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        global cached_payload
        if self.path in ("/health", "/health/"):
            payload = f"ok version={EXPORTER_VERSION}\n".encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        if self.path not in ("/metrics", "/metrics/"):
            self.send_response(404)
            self.end_headers()
            return
        user_agent = self.headers.get("User-Agent", "")
        with state_lock:
            try:
                if user_agent.startswith("Prometheus/"):
                    payload_text = refresh_for_prometheus()
                else:
                    if previous is None:
                        payload_text = refresh_for_prometheus()
                    else:
                        payload_text = cached_payload
            except Exception as exc:
                payload_text = (
                    "# HELP qnap_realtime_exporter_build_info Realtime exporter build information.\n"
                    "# TYPE qnap_realtime_exporter_build_info gauge\n"
                    f'qnap_realtime_exporter_build_info{{version="{prom_escape(EXPORTER_VERSION)}"}} 1\n'
                    "# HELP qnap_realtime_exporter_last_success_timestamp_seconds Unix timestamp of the most recent successful collection.\n"
                    "# TYPE qnap_realtime_exporter_last_success_timestamp_seconds gauge\n"
                    f"qnap_realtime_exporter_last_success_timestamp_seconds {last_success_timestamp:.6f}\n"
                    "# HELP qnap_realtime_collector_up Realtime collector status.\n"
                    "# TYPE qnap_realtime_collector_up gauge\n"
                    "qnap_realtime_collector_up 0\n"
                    f"# collector error: {str(exc).replace(chr(10), ' ')}\n"
                )
                cached_payload = payload_text
        payload = payload_text.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format_string, *args):
        return


def main():
    print(f"QNAP realtime exporter v{EXPORTER_VERSION} listening on :{PORT}; proc={PROC_ROOT}; sys={SYS_ROOT}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
