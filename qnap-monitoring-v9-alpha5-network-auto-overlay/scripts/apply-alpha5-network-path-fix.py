#!/usr/bin/env python3
from __future__ import annotations

import argparse
import re
from pathlib import Path

ROOT = Path.cwd()
VERSION_OLD = "9.0.0-alpha.4"
VERSION_NEW = "9.0.0-alpha.5"

EXPORTER = ROOT / "exporters/qnap-realtime-exporter/qnap-realtime-exporter.py"
MANAGER = ROOT / "app/collectors/manager.py"
FRONTEND = ROOT / "frontend/src/App.vue"
VERSION_FILES = [
    ROOT / "Dockerfile",
    ROOT / "docker-compose.yml",
    ROOT / "frontend/package.json",
    ROOT / ".github/workflows/build-and-push.yml",
]

NETWORK_BLOCK = r'''def _interface_sort_key(interface):
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"([0-9]+)", interface)]


def _physical_interfaces(network):
    rows = []
    for interface in network:
        if ignored_interface(interface) or interface_type(interface) != "physical":
            continue
        state = interface_state(interface)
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
'''

MANAGER_MERGE_BLOCK = r'''    @staticmethod
    def _is_dynamic_network_metric(name: str) -> bool:
        return name.startswith((
            "qnap_host_network_primary_",
            "qnap_host_network_summary_",
            "qnap_host_network_route_",
            "qnap_host_network_adapter_",
            "qnap_host_network_aggregate_",
        ))

    async def _merge_samples(self, samples: list[MetricSample], replace_network: bool = False) -> None:
        async with self._lock:
            if replace_network:
                stale_keys = [
                    key for key, current in self.latest.items()
                    if self._is_dynamic_network_metric(current.name)
                ]
                for key in stale_keys:
                    del self.latest[key]
            for sample in samples:
                key = (sample.name, tuple(sorted(sample.labels.items())))
                self.latest[key] = sample
'''

MANAGER_NETWORK_BLOCK = r'''        system_info = sample("qnap_host_system_info")
        network_info = sample("qnap_host_network_primary_info")
        network = {
            "rx_bps": None,
            "tx_bps": None,
            "speed_mbps": None,
            "counter_available": None,
            "interface": "",
            "alias": "",
            "adapter_name": "",
            "interface_type": "",
            "link_state": "",
            "selection": "",
            "route_interface": "",
            "route_interface_type": "",
            "members": "",
            "active_members": "",
            "member_count": 0,
            "active_member_count": 0,
            "bond_mode": "",
        }
        if network_info:
            primary_interface = network_info.labels.get("interface", "")
            primary_filter = {"interface": primary_interface} if primary_interface else None
            network["rx_bps"] = value("qnap_host_network_primary_receive_bytes_per_second", primary_filter)
            network["tx_bps"] = value("qnap_host_network_primary_transmit_bytes_per_second", primary_filter)
            network["speed_mbps"] = value("qnap_host_network_primary_speed_mbps", primary_filter)
            network["counter_available"] = value("qnap_host_network_primary_counter_available", primary_filter)
            for key in (
                "interface", "alias", "interface_type", "link_state", "selection",
                "route_interface", "route_interface_type", "members", "active_members", "bond_mode",
            ):
                network[key] = network_info.labels.get(key, "")
            network["adapter_name"] = network_info.labels.get("adapter", "")
            for key in ("member_count", "active_member_count"):
                try:
                    network[key] = int(network_info.labels.get(key, "0") or 0)
                except ValueError:
                    network[key] = 0
        else:
            network["rx_bps"] = value("qnap_host_network_primary_receive_bytes_per_second")
            network["tx_bps"] = value("qnap_host_network_primary_transmit_bytes_per_second")
            network["speed_mbps"] = value("qnap_host_network_primary_speed_mbps")
            network["counter_available"] = value("qnap_host_network_primary_counter_available")

        network["is_aggregated"] = network.get("selection") == "link_aggregation" or network.get("interface_type") == "bond"

        network_adapters = []
        for item in named_samples("qnap_host_network_adapter_receive_bytes_per_second"):
            interface = item.labels.get("interface", "")
            row = dict(item.labels)
            row["rx_bps"] = item.value
            row["tx_bps"] = value("qnap_host_network_adapter_transmit_bytes_per_second", {"interface": interface})
            row["speed_mbps"] = value("qnap_host_network_adapter_speed_mbps", {"interface": interface})
            row["link_up"] = value("qnap_host_network_adapter_link_up", {"interface": interface})
            info = sample("qnap_host_network_adapter_info", {"interface": interface})
            if info:
                row.update(info.labels)
            row["is_primary"] = interface == network.get("interface")
            network_adapters.append(row)
        network_adapters.sort(key=lambda row: (int(str(row.get("adapter", "0")).split()[-1]) if str(row.get("adapter", "")).split()[-1].isdigit() else 999, str(row.get("interface", ""))))

        network_aggregates = []
        for item in named_samples("qnap_host_network_aggregate_receive_bytes_per_second"):
            interface = item.labels.get("interface", "")
            row = dict(item.labels)
            row["rx_bps"] = item.value
            row["tx_bps"] = value("qnap_host_network_aggregate_transmit_bytes_per_second", {"interface": interface})
            row["speed_mbps"] = value("qnap_host_network_aggregate_speed_mbps", {"interface": interface})
            row["link_up"] = value("qnap_host_network_aggregate_link_up", {"interface": interface})
            info = sample("qnap_host_network_aggregate_info", {"interface": interface})
            if info:
                row.update(info.labels)
            row["is_primary"] = interface == network.get("interface")
            network_aggregates.append(row)
        network_aggregates.sort(key=lambda row: (0 if row.get("is_primary") else 1, str(row.get("interface", ""))))
'''

def _decode_ui(text: str) -> str:
    return text.encode("ascii").decode("unicode_escape")


FRONTEND_HELPERS = _decode_ui(r'''function formatRate(value) { return value == null ? '\u2014' : `${formatBytes(value)}/s` }
function splitNetworkMembers(value) {
  return String(value || '').split(',').map(item => item.trim()).filter(Boolean)
}
function networkPathLabel(network) {
  if (!network?.interface || network.interface === 'none') return '\u672a\u8fde\u901a'
  if (network.is_aggregated || network.selection === 'link_aggregation' || network.interface_type === 'bond') return '\u94fe\u8def\u805a\u5408'
  if (network.interface_type === 'physical') return '\u7269\u7406 Adapter'
  return '\u81ea\u52a8\u8bc6\u522b'
}
function networkMainLabel(network) {
  if (!network?.interface || network.interface === 'none') return '\u672a\u8bc6\u522b\u5230\u8fde\u901a\u901a\u8def'
  if (network.is_aggregated || network.selection === 'link_aggregation' || network.interface_type === 'bond') {
    return `\u94fe\u8def\u805a\u5408 \u00b7 ${network.interface}`
  }
  const label = network.adapter_name || network.alias || network.interface
  return label === network.interface ? network.interface : `${label} \u00b7 ${network.interface}`
}
function networkLinkInfo(network) {
  if (!network?.interface || network.interface === 'none') return '\u2014'
  const members = splitNetworkMembers(network.members)
  if (network.is_aggregated || network.selection === 'link_aggregation' || network.interface_type === 'bond') {
    const parts = []
    if (members.length) parts.push(members.join(' + '))
    if (network.bond_mode) parts.push(network.bond_mode)
    parts.push(network.link_state || 'unknown')
    return parts.join(' \u00b7 ')
  }
  const parts = []
  if (network.speed_mbps) parts.push(`${formatNumber(network.speed_mbps,0)} Mbps`)
  parts.push(network.link_state || 'unknown')
  return parts.join(' \u00b7 ')
}
function networkAggregateMembers(row) {
  const members = splitNetworkMembers(row?.members)
  return members.length ? members.join(' + ') : '\u2014'
}
''')

NETWORK_CARD = _decode_ui(r'''          <article class="overview-card">
            <div class="overview-title"><span>\u7f51\u7edc\u6d41\u91cf</span><small>{{ networkPathLabel(summary?.network) }}</small></div>
            <strong>\u2193 {{ formatRate(summary?.network?.rx_bps) }}</strong>
            <div class="kv-list"><div><span>\u5f53\u524d\u4e0a\u4f20</span><b>\u2191 {{ formatRate(summary?.network?.tx_bps) }}</b></div><div><span>\u5f53\u524d\u901a\u8def</span><b>{{ networkMainLabel(summary?.network) }}</b></div><div><span>\u94fe\u8def\u4fe1\u606f</span><b>{{ networkLinkInfo(summary?.network) }}</b></div></div>
          </article>''')

NETWORK_PANEL = _decode_ui(r'''        <section class="panel"><div class="panel-title"><h2>\u7f51\u7edc\u4e0a\u4f20\u4e0e\u4e0b\u8f7d\u8d8b\u52bf</h2><span>{{ networkMainLabel(summary?.network) }} \u00b7 \u81ea\u52a8\u8bc6\u522b\u5f53\u524d\u8fde\u901a\u901a\u8def</span></div><div ref="realtimeNetworkEl" class="chart"></div>
          <div v-if="summary?.network_aggregates?.length" class="table-wrap"><table><thead><tr><th>\u89d2\u8272</th><th>\u805a\u5408\u63a5\u53e3</th><th>\u72b6\u6001</th><th>\u805a\u5408\u6a21\u5f0f</th><th>\u6210\u5458</th><th>\u5f53\u524d\u4e0b\u8f7d</th><th>\u5f53\u524d\u4e0a\u4f20</th></tr></thead><tbody>
            <tr v-for="(row, i) in summary.network_aggregates" :key="`${row.interface}-${i}`"><td>{{ row.is_primary ? '\u4e3b\u901a\u8def' : '\u805a\u5408\u63a5\u53e3' }}</td><td>{{ row.interface }}</td><td>{{ row.link_state || (row.link_up ? 'up' : 'down') }}</td><td>{{ row.bond_mode || '\u2014' }}</td><td>{{ networkAggregateMembers(row) }}</td><td>\u2193 {{ formatRate(row.rx_bps) }}</td><td>\u2191 {{ formatRate(row.tx_bps) }}</td></tr>
          </tbody></table></div>
          <div class="table-wrap"><table><thead><tr><th>QTS \u5bf9\u5e94</th><th>\u7269\u7406\u63a5\u53e3</th><th>\u72b6\u6001</th><th>\u6240\u5c5e\u805a\u5408</th><th>\u94fe\u8def</th><th>\u5f53\u524d\u4e0b\u8f7d</th><th>\u5f53\u524d\u4e0a\u4f20</th></tr></thead><tbody>
            <tr v-for="(row, i) in summary?.network_adapters || []" :key="`${row.interface}-${i}`"><td>{{ row.adapter || `Adapter ${i+1}` }}</td><td>{{ row.interface }}</td><td>{{ row.link_state || (row.link_up ? 'up' : 'down') }}</td><td>{{ row.aggregate || '\u2014' }}</td><td>{{ row.speed_mbps ? `${formatNumber(row.speed_mbps,0)} Mbps` : '\u2014' }}</td><td>\u2193 {{ formatRate(row.rx_bps) }}</td><td>\u2191 {{ formatRate(row.tx_bps) }}</td></tr>
          </tbody></table></div><div v-if="!summary?.network_adapters?.length && !summary?.network_aggregates?.length" class="empty">\u5f53\u524d\u672a\u8bc6\u522b\u5230\u53ef\u7528\u7f51\u7edc\u901a\u8def\u3002</div>
        </section>

        <div class="section-label"><h2>\u786c\u76d8\u4e0e\u5b58\u50a8</h2>''')


def read(path: Path) -> str:
    if not path.exists():
        raise SystemExit(f"Missing required file: {path}")
    return path.read_text(encoding="utf-8")


def write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


def sub_once(text: str, pattern: str, replacement: str, label: str) -> str:
    updated, count = re.subn(pattern, lambda _match: replacement, text, count=1, flags=re.S)
    if count != 1:
        raise SystemExit(f"Unable to patch {label}; expected exactly one match, got {count}")
    return updated


def state() -> str:
    exporter = read(EXPORTER)
    if "def _select_main_network_interface" in exporter and VERSION_NEW in "".join(read(path) for path in VERSION_FILES if path.exists()):
        return "applied"
    if "primary = route_interface if route_interface in physical else (physical[0] if physical else route_interface)" not in exporter:
        return "unsupported"
    return "ready"


def apply() -> None:
    current_state = state()
    if current_state == "applied":
        print("Alpha.5 network path fix is already applied.")
        return
    if current_state != "ready":
        raise SystemExit("Repository is not the expected Alpha.4 network baseline.")

    exporter_before = read(EXPORTER)
    cpu_prefix_before = exporter_before.split("def _interface_sort_key(interface):", 1)[0]
    exporter_after = sub_once(
        exporter_before,
        r"def _interface_sort_key\(interface\):.*?\n\ndef system_lines\(\):",
        NETWORK_BLOCK + "\n\ndef system_lines():",
        "realtime network topology block",
    )
    cpu_prefix_after = exporter_after.split("def _interface_sort_key(interface):", 1)[0]
    if cpu_prefix_before != cpu_prefix_after:
        raise SystemExit("Safety check failed: CPU code changed while applying network-only patch.")
    write(EXPORTER, exporter_after)

    manager = read(MANAGER)
    manager = sub_once(
        manager,
        r"    async def _merge_samples\(self, samples: list\[MetricSample\]\) -> None:.*?\n\n    async def _merge_manual_memory_samples",
        MANAGER_MERGE_BLOCK + "\n    async def _merge_manual_memory_samples",
        "manager realtime merge block",
    )
    manager = manager.replace(
        "await self._merge_samples(realtime_samples)",
        "await self._merge_samples(realtime_samples, replace_network=True)",
        1,
    )
    manager = sub_once(
        manager,
        r"                async with self\._lock:\n                    for sample in samples:\n                        key = \(sample\.name, tuple\(sorted\(sample\.labels\.items\(\)\)\)\)\n                        self\.latest\[key\] = sample",
        "                await self._merge_samples(samples, replace_network=(target.name == \"realtime\"))",
        "collector realtime merge call",
    )
    manager = sub_once(
        manager,
        r"        system_info = sample\(\"qnap_host_system_info\"\).*?\n\n        pcie_devices = \[\]",
        MANAGER_NETWORK_BLOCK + "\n        pcie_devices = []",
        "manager network summary block",
    )
    write(MANAGER, manager)

    frontend = read(FRONTEND)
    frontend = sub_once(
        frontend,
        r"function formatRate\(value\) \{ return value == null \? '\u2014' : `\$\{formatBytes\(value\)\}/s` \}",
        FRONTEND_HELPERS.rstrip(),
        "frontend network helpers",
    )
    frontend = sub_once(
        frontend,
        r"          <article class=\"overview-card\">\n            <div class=\"overview-title\"><span>\u7f51\u7edc\u6d41\u91cf</span><small>\u7269\u7406 Adapter</small></div>.*?\n          </article>",
        NETWORK_CARD,
        "frontend network overview card",
    )
    frontend = sub_once(
        frontend,
        r"        <section class=\"panel\"><div class=\"panel-title\"><h2>\u7f51\u7edc\u4e0a\u4f20\u4e0e\u4e0b\u8f7d\u8d8b\u52bf</h2>.*?\n        </section>\n\n        <div class=\"section-label\"><h2>\u786c\u76d8\u4e0e\u5b58\u50a8</h2>",
        NETWORK_PANEL,
        "frontend network detail panel",
    )
    write(FRONTEND, frontend)

    for path in VERSION_FILES:
        if not path.exists():
            continue
        text = read(path)
        if VERSION_OLD in text:
            write(path, text.replace(VERSION_OLD, VERSION_NEW))

    print("Applied Alpha.5 network-only path selection fix.")
    print("CPU acquisition code was byte-for-byte preserved before the network block.")
    print("Primary network now follows route topology, prefers active Bond/Trunk, and falls back to active physical adapters.")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    current_state = state()
    if args.check or not args.apply:
        print(f"State: {current_state}")
        print("Scope: network only; CPU remains Alpha.4 unchanged")
        print("Network: route -> qvs/bridge -> bond/trunk -> physical adapter auto-selection")
        if not args.apply:
            return
    apply()


if __name__ == "__main__":
    main()
