#!/usr/bin/env python3
import os
import re
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PROC_ROOT = os.environ.get("QNAP_REALTIME_PROC_ROOT", "/host-proc")
SYS_ROOT = os.environ.get("QNAP_REALTIME_SYS_ROOT", "/host-sys")
CONFIG_ROOT = os.environ.get("QNAP_REALTIME_CONFIG_ROOT", "/host-etc-config")
HOSTNAME = os.environ.get("QNAP_HOSTNAME", "QNAP-NAS")
PORT = int(os.environ.get("QNAP_REALTIME_EXPORTER_PORT", "9277"))
# Only the panel in the same container reads this; QNAP_EXPORTER_BIND=0.0.0.0 opens it to the network.
BIND = os.environ.get("QNAP_EXPORTER_BIND", "127.0.0.1")
BIND_RETRY_SECONDS = 30
EXPORTER_VERSION = os.environ.get("QNAP_REALTIME_EXPORTER_VERSION", "8.16")
# Each reading covers everything since the reading about this long ago, so no moment between two
# readings goes unseen. A one-second glance every five seconds was off by 10 points on average, 21 at worst.
AVERAGE_SECONDS = max(2.0, min(60.0, float(os.environ.get("QNAP_REALTIME_AVERAGE_SECONDS", "5"))))
# Only for the first reading, or after a long pause, when there is nothing recent to compare with.
SAMPLE_WINDOW_SECONDS = max(0.2, min(2.0, float(os.environ.get("QNAP_REALTIME_SAMPLE_SECONDS", "1"))))
MAX_WINDOW_SECONDS = 90.0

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
snapshots = deque(maxlen=64)
cached_payload = ""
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
        # SunPanel uses gopsutil cpu.Percent(). On Linux gopsutil reads the ten
        # /proc/stat CPU counters, then removes guest/guest_nice from Total
        # because those values are already included in user/nice.
        for raw in fields[1:11]:
            try:
                values.append(int(raw))
            except ValueError:
                values.append(0)
        while len(values) < 10:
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
        delta = [max(0, values[index] - previous_values[index]) for index in range(10)]

        #   total = all counters - guest - guest_nice (already inside user and nice)
        #   busy  = total - idle - iowait
        # qnap_realtime_effective_scrape_interval_seconds reports the seconds covered.
        guest = delta[8]
        guest_nice = delta[9]
        total = sum(delta) - guest - guest_nice
        if total <= 0:
            continue

        user_ticks = delta[0] + delta[1]
        system_ticks = delta[2]
        idle_ticks = delta[3]
        iowait_ticks = delta[4]
        irq_ticks = delta[5]
        softirq_ticks = delta[6]
        steal_ticks = delta[7]
        busy_ticks = max(0, total - idle_ticks - iowait_ticks)
        legacy_busy_ticks = max(0, total - idle_ticks)

        cpu = "total" if key == "cpu" else key[3:]
        labels = f'{{cpu="{prom_escape(cpu)}",source="proc",method="proc_stat_average"}}'
        values_map = {
            # Keep the established metric name as the dashboard main CPU.
            "usage_percent": busy_ticks * 100.0 / total,
            "active_percent": busy_ticks * 100.0 / total,
            # Diagnostic metric preserving the Alpha.3 100-idle view.
            "usage_including_iowait_percent": legacy_busy_ticks * 100.0 / total,
            "user_percent": user_ticks * 100.0 / total,
            "system_percent": system_ticks * 100.0 / total,
            "iowait_percent": iowait_ticks * 100.0 / total,
            "irq_percent": irq_ticks * 100.0 / total,
            "softirq_percent": softirq_ticks * 100.0 / total,
            "steal_percent": steal_ticks * 100.0 / total,
            "idle_percent": idle_ticks * 100.0 / total,
        }
        for suffix, value in values_map.items():
            lines.append(f"qnap_host_cpu_{suffix}{labels} {value:.6f}")
    return lines

def _interface_sort_key(interface):
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"([0-9]+)", interface)]


def _physical_interfaces(network):
    rows = []
    for interface in network:
        if ignored_interface(interface) or interface_type(interface) != "physical":
            continue
        rows.append((0 if _interface_connected(interface) else 1, _interface_sort_key(interface), interface))
    return [item[2] for item in sorted(rows)]


def _aggregate_interfaces(network):
    rows = []
    for interface in network:
        if ignored_interface(interface) or interface_type(interface) != "bond":
            continue
        rows.append((0 if _interface_connected(interface) else 1, _interface_sort_key(interface), interface))
    return [item[2] for item in sorted(rows)]


def _interface_connected(interface):
    state = interface_state(interface)
    carrier = read_text(os.path.join(interface_path(interface), "carrier")).strip()
    if carrier == "1":
        return True
    if carrier == "0":
        return False
    return state in ("up", "unknown")


def _bond_members(interface):
    raw = read_text(os.path.join(interface_path(interface), "bonding", "slaves")).strip()
    members = [item for item in raw.split() if item]
    if members:
        return members

    proc_bond = os.path.join(PROC_ROOT, "net", "bonding", interface)
    for line in read_text(proc_bond).splitlines():
        if line.lower().startswith("slave interface:"):
            member = line.split(":", 1)[1].strip()
            if member:
                members.append(member)
    return members


def _bond_mode(interface):
    raw = read_text(os.path.join(interface_path(interface), "bonding", "mode")).strip()
    if raw:
        return raw
    proc_bond = os.path.join(PROC_ROOT, "net", "bonding", interface)
    for line in read_text(proc_bond).splitlines():
        if line.lower().startswith("bonding mode:"):
            return line.split(":", 1)[1].strip()
    return ""


def _lower_interfaces(interface):
    path = interface_path(interface)
    found = []
    brif = os.path.join(path, "brif")
    if os.path.isdir(brif):
        try:
            found.extend(os.listdir(brif))
        except OSError:
            pass
    try:
        entries = os.listdir(path)
    except OSError:
        entries = []
    for entry in entries:
        if entry.startswith("lower_") and len(entry) > 6:
            found.append(entry[6:])
    unique = []
    for item in found:
        if item and item not in unique:
            unique.append(item)
    return unique


def _route_backing_candidates(interface, network, seen=None):
    if not interface or interface not in network:
        return []
    seen = set() if seen is None else set(seen)
    if interface in seen:
        return []
    seen.add(interface)

    kind = interface_type(interface)
    if kind in ("bond", "physical"):
        return [interface] if _interface_connected(interface) else []

    candidates = []
    for child in _lower_interfaces(interface):
        if child not in network:
            continue
        for candidate in _route_backing_candidates(child, network, seen):
            if candidate not in candidates:
                candidates.append(candidate)
    return candidates


def _network_rate(old, current, interface, interval):
    rx, tx = current["network"].get(interface, (0, 0))
    old_values = old["network"].get(interface)
    if old_values is None:
        return rx, tx, 0.0, 0.0
    old_rx, old_tx = old_values
    return rx, tx, max(0, rx - old_rx) / interval, max(0, tx - old_tx) / interval


def _traffic_score(old, current, interface, interval):
    _, _, rx_rate, tx_rate = _network_rate(old, current, interface, interval)
    return rx_rate + tx_rate


def _select_main_network_interface(old, current, interval):
    network = current["network"]
    route_interface = current.get("primary", "")
    route_candidates = _route_backing_candidates(route_interface, network)

    route_bonds = [
        interface for interface in route_candidates
        if interface_type(interface) == "bond" and _interface_connected(interface)
    ]
    if route_bonds:
        selected = max(route_bonds, key=lambda name: _traffic_score(old, current, name, interval))
        return selected, "link_aggregation"

    route_physical = [
        interface for interface in route_candidates
        if interface_type(interface) == "physical" and _interface_connected(interface)
    ]
    if route_physical:
        selected = max(route_physical, key=lambda name: _traffic_score(old, current, name, interval))
        return selected, "physical_adapter"

    if route_interface in network and _interface_connected(route_interface):
        kind = interface_type(route_interface)
        if kind == "bond":
            return route_interface, "link_aggregation"
        if kind == "physical":
            return route_interface, "physical_adapter"

    connected_bonds = [
        interface for interface in _aggregate_interfaces(network)
        if _interface_connected(interface)
    ]
    if connected_bonds:
        selected = max(connected_bonds, key=lambda name: _traffic_score(old, current, name, interval))
        return selected, "link_aggregation"

    connected_physical = [
        interface for interface in _physical_interfaces(network)
        if _interface_connected(interface)
    ]
    if connected_physical:
        selected = max(connected_physical, key=lambda name: _traffic_score(old, current, name, interval))
        return selected, "physical_adapter"

    if route_interface in network and not ignored_interface(route_interface):
        return route_interface, "route_fallback"
    return "", "no_connection"


def network_lines(old, current, interval):
    namespace = current["namespace_source"]
    route_interface = current.get("primary", "")
    route_kind = interface_type(route_interface) if route_interface else "none"
    physical = _physical_interfaces(current["network"])
    aggregates = _aggregate_interfaces(current["network"])
    primary, selection = _select_main_network_interface(old, current, interval)
    lines = []

    membership = {}
    for aggregate in aggregates:
        for member in _bond_members(aggregate):
            membership[member] = aggregate

    for index, interface in enumerate(physical, start=1):
        rx, tx, rx_rate, tx_rate = _network_rate(old, current, interface, interval)
        state = interface_state(interface)
        alias = interface_alias(interface)
        speed = interface_speed(interface)
        adapter = f"Adapter {index}"
        aggregate = membership.get(interface, "")
        labels = (
            f'{{adapter="{adapter}",interface="{prom_escape(interface)}",source="proc",'
            f'namespace_source="{prom_escape(namespace)}"}}'
        )
        info = (
            f'{{adapter="{adapter}",interface="{prom_escape(interface)}",alias="{prom_escape(alias)}",'
            f'interface_type="physical",link_state="{prom_escape(state)}",'
            f'aggregate="{prom_escape(aggregate)}"}}'
        )
        lines.extend([
            f"qnap_host_network_adapter_receive_bytes_per_second{labels} {rx_rate:.6f}",
            f"qnap_host_network_adapter_transmit_bytes_per_second{labels} {tx_rate:.6f}",
            f"qnap_host_network_adapter_receive_bytes_total{labels} {rx}",
            f"qnap_host_network_adapter_transmit_bytes_total{labels} {tx}",
            f"qnap_host_network_adapter_speed_mbps{labels} {speed}",
            f"qnap_host_network_adapter_link_up{labels} {1 if _interface_connected(interface) else 0}",
            f"qnap_host_network_adapter_info{info} 1",
        ])

    for interface in aggregates:
        rx, tx, rx_rate, tx_rate = _network_rate(old, current, interface, interval)
        state = interface_state(interface)
        alias = interface_alias(interface)
        speed = interface_speed(interface)
        members = _bond_members(interface)
        active_members = [member for member in members if _interface_connected(member)]
        mode = _bond_mode(interface)
        labels = (
            f'{{interface="{prom_escape(interface)}",source="proc",aggregate_type="bond",'
            f'namespace_source="{prom_escape(namespace)}"}}'
        )
        info = (
            f'{{interface="{prom_escape(interface)}",alias="{prom_escape(alias)}",'
            f'aggregate_type="bond",link_state="{prom_escape(state)}",'
            f'members="{prom_escape(",".join(members))}",active_members="{prom_escape(",".join(active_members))}",'
            f'member_count="{len(members)}",active_member_count="{len(active_members)}",'
            f'bond_mode="{prom_escape(mode)}"}}'
        )
        lines.extend([
            f"qnap_host_network_aggregate_receive_bytes_per_second{labels} {rx_rate:.6f}",
            f"qnap_host_network_aggregate_transmit_bytes_per_second{labels} {tx_rate:.6f}",
            f"qnap_host_network_aggregate_receive_bytes_total{labels} {rx}",
            f"qnap_host_network_aggregate_transmit_bytes_total{labels} {tx}",
            f"qnap_host_network_aggregate_speed_mbps{labels} {speed}",
            f"qnap_host_network_aggregate_link_up{labels} {1 if _interface_connected(interface) else 0}",
            f"qnap_host_network_aggregate_info{info} 1",
        ])

    lines.append(
        f'qnap_host_network_route_info{{route_interface="{prom_escape(route_interface or "none")}",'
        f'interface_type="{prom_escape(route_kind)}",selected_interface="{prom_escape(primary or "none")}",'
        f'selection="{prom_escape(selection)}"}} 1'
    )

    if not primary or primary not in current["network"]:
        base = (
            f'{{interface="none",source="proc",namespace_source="{prom_escape(namespace)}",'
            f'selection="no_connection"}}'
        )
        return lines + [
            f"qnap_host_network_primary_receive_bytes_per_second{base} 0",
            f"qnap_host_network_primary_transmit_bytes_per_second{base} 0",
            f"qnap_host_network_primary_receive_bytes_total{base} 0",
            f"qnap_host_network_primary_transmit_bytes_total{base} 0",
            f"qnap_host_network_primary_counter_available{base} 0",
            f'qnap_host_network_primary_info{{interface="none",alias="none",adapter="none",interface_type="none",link_state="down",selection="no_connection",route_interface="{prom_escape(route_interface or "none")}",route_interface_type="{prom_escape(route_kind)}",members="",active_members="",member_count="0",active_member_count="0",bond_mode=""}} 1',
            f'qnap_host_network_summary_collector_up{{selection="no_connection",namespace_source="{prom_escape(namespace)}",primary_interface="none"}} 0',
        ]

    rx, tx, rx_rate, tx_rate = _network_rate(old, current, primary, interval)
    state = interface_state(primary)
    alias = interface_alias(primary)
    kind = interface_type(primary)
    speed = interface_speed(primary)
    link = 1 if _interface_connected(primary) else 0
    adapter_index = physical.index(primary) + 1 if primary in physical else 0
    adapter_name = f"Adapter {adapter_index}" if adapter_index else ("Link Aggregation" if kind == "bond" else primary)
    members = _bond_members(primary) if kind == "bond" else []
    active_members = [member for member in members if _interface_connected(member)]
    mode = _bond_mode(primary) if kind == "bond" else ""
    base = (
        f'{{interface="{prom_escape(primary)}",source="proc",namespace_source="{prom_escape(namespace)}",'
        f'selection="{prom_escape(selection)}"}}'
    )
    info = (
        f'{{interface="{prom_escape(primary)}",alias="{prom_escape(alias)}",adapter="{prom_escape(adapter_name)}",'
        f'interface_type="{prom_escape(kind)}",link_state="{prom_escape(state)}",selection="{prom_escape(selection)}",'
        f'route_interface="{prom_escape(route_interface or "none")}",route_interface_type="{prom_escape(route_kind)}",'
        f'members="{prom_escape(",".join(members))}",active_members="{prom_escape(",".join(active_members))}",'
        f'member_count="{len(members)}",active_member_count="{len(active_members)}",bond_mode="{prom_escape(mode)}"}}'
    )
    summary = (
        f'{{selection="{prom_escape(selection)}",namespace_source="{prom_escape(namespace)}",'
        f'primary_interface="{prom_escape(primary)}"}}'
    )
    lines.extend([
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
    ])
    return lines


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
        "# HELP qnap_realtime_effective_scrape_interval_seconds Actual interval between realtime metric refreshes.",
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


def pick_baseline(history, now):
    """The newest snapshot that is a full averaging period old, else the oldest usable one."""
    baseline = None
    for item in history:
        age = now - item["monotonic"]
        if age > MAX_WINDOW_SECONDS or age < 1.0:
            continue
        if baseline is None or age >= AVERAGE_SECONDS * 0.9:
            baseline = item
    return baseline


def refresh_for_prometheus():
    global cached_payload, last_success_timestamp
    current = snapshot()
    old = pick_baseline(snapshots, current["monotonic"])
    if old is None:
        old = current
        time.sleep(SAMPLE_WINDOW_SECONDS)
        current = snapshot()
        snapshots.append(old)
    snapshots.append(current)
    while snapshots and current["monotonic"] - snapshots[0]["monotonic"] > MAX_WINDOW_SECONDS:
        snapshots.popleft()
    cached_payload = build_payload(old, current)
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
        # V9 no longer has a Prometheus server. Every /metrics scrape is a
        # real host snapshot so CPU and network delta metrics continue moving.
        # state_lock serializes automatic and manual refreshes safely.
        with state_lock:
            try:
                payload_text = refresh_for_prometheus()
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
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format_string, *args):
        return


def serve_forever(handler):
    """Listen on BIND:PORT; if the port is taken, say so and try again instead of
    ending the process that the other exporters share."""
    while True:
        try:
            server = ThreadingHTTPServer((BIND, PORT), handler)
            break
        except OSError as exc:
            print(f"cannot listen on {BIND}:{PORT}: {exc}; retrying in {BIND_RETRY_SECONDS:g} s", flush=True)
            time.sleep(BIND_RETRY_SECONDS)
    server.serve_forever()


def main():
    print(f"QNAP realtime exporter v{EXPORTER_VERSION} listening on {BIND}:{PORT}; proc={PROC_ROOT}; sys={SYS_ROOT}", flush=True)
    serve_forever(Handler)


if __name__ == "__main__":
    main()
