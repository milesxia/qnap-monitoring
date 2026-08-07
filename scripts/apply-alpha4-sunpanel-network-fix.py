#!/usr/bin/env python3
from __future__ import annotations

import argparse
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION_FROM = "9.0.0-alpha.3"
VERSION_TO = "9.0.0-alpha.4"


def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def write(path: str, text: str) -> None:
    (ROOT / path).write_text(text, encoding="utf-8")


def replace_once(text: str, old: str, new: str, label: str) -> str:
    count = text.count(old)
    if count != 1:
        raise RuntimeError(f"{label}: expected exactly one match, found {count}")
    return text.replace(old, new, 1)


def replace_between(text: str, start: str, end: str, replacement: str, label: str) -> str:
    start_index = text.find(start)
    if start_index < 0:
        raise RuntimeError(f"{label}: start marker not found: {start!r}")
    end_index = text.find(end, start_index)
    if end_index < 0:
        raise RuntimeError(f"{label}: end marker not found: {end!r}")
    return text[:start_index] + replacement + text[end_index:]


PARSE_CPU = '''def parse_cpu():
    result = {}
    for line in read_text(CPU_STAT).splitlines():
        if not re.match(r"^cpu(?:[0-9]+)?\\s", line):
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

'''


CPU_LINES = '''def cpu_lines(old, current):
    lines = []
    for key, values in current["cpu"].items():
        previous_values = old["cpu"].get(key)
        if previous_values is None:
            continue
        delta = [max(0, values[index] - previous_values[index]) for index in range(10)]

        # Match SunPanel/gopsutil v3 cpu.Percent() semantics:
        #   total = all counters - guest - guest_nice
        #   busy  = total - idle - iowait
        # SunPanel samples for one second. qnap_realtime_sample_window_seconds
        # reports the actual window used by this exporter.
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
        labels = f'{{cpu="{prom_escape(cpu)}",source="proc",method="sunpanel_gopsutil_1s"}}'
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

'''


NETWORK_LINES = '''def _interface_sort_key(interface):
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"([0-9]+)", interface)]


def _physical_interfaces(network):
    rows = []
    for interface in network:
        if ignored_interface(interface) or interface_type(interface) != "physical":
            continue
        state = interface_state(interface)
        rows.append((0 if state == "up" else 1, _interface_sort_key(interface), interface))
    return [item[2] for item in sorted(rows)]


def _aggregate_interfaces(network):
    rows = []
    for interface in network:
        if ignored_interface(interface) or interface_type(interface) != "bond":
            continue
        state = interface_state(interface)
        rows.append((0 if state == "up" else 1, _interface_sort_key(interface), interface))
    return [item[2] for item in sorted(rows)]


def _network_rate(old, current, interface, interval):
    rx, tx = current["network"].get(interface, (0, 0))
    old_values = old["network"].get(interface)
    if old_values is None:
        return rx, tx, 0.0, 0.0
    old_rx, old_tx = old_values
    return rx, tx, max(0, rx - old_rx) / interval, max(0, tx - old_tx) / interval


def network_lines(old, current, interval):
    namespace = current["namespace_source"]
    route_interface = current.get("primary", "")
    physical = _physical_interfaces(current["network"])
    aggregates = _aggregate_interfaces(current["network"])
    lines = []

    # QTS Resource Monitor exposes physical Adapters separately. qvs*, docker*,
    # lxcbr* and veth* therefore do not become the main network metric anymore.
    # Keep one compatibility primary metric for the V9 overview/history and emit
    # all physical adapters as first-class series for the detail table.
    primary = route_interface if route_interface in physical else (physical[0] if physical else route_interface)

    for index, interface in enumerate(physical, start=1):
        rx, tx, rx_rate, tx_rate = _network_rate(old, current, interface, interval)
        state = interface_state(interface)
        alias = interface_alias(interface)
        speed = interface_speed(interface)
        adapter = f"Adapter {index}"
        labels = (
            f'{{adapter="{adapter}",interface="{prom_escape(interface)}",source="proc",'
            f'namespace_source="{prom_escape(namespace)}"}}'
        )
        info = (
            f'{{adapter="{adapter}",interface="{prom_escape(interface)}",alias="{prom_escape(alias)}",'
            f'interface_type="physical",link_state="{prom_escape(state)}"}}'
        )
        lines.extend([
            f"qnap_host_network_adapter_receive_bytes_per_second{labels} {rx_rate:.6f}",
            f"qnap_host_network_adapter_transmit_bytes_per_second{labels} {tx_rate:.6f}",
            f"qnap_host_network_adapter_receive_bytes_total{labels} {rx}",
            f"qnap_host_network_adapter_transmit_bytes_total{labels} {tx}",
            f"qnap_host_network_adapter_speed_mbps{labels} {speed}",
            f"qnap_host_network_adapter_link_up{labels} {1 if state == 'up' else 0}",
            f"qnap_host_network_adapter_info{info} 1",
        ])

    for interface in aggregates:
        rx, tx, rx_rate, tx_rate = _network_rate(old, current, interface, interval)
        state = interface_state(interface)
        alias = interface_alias(interface)
        speed = interface_speed(interface)
        labels = (
            f'{{interface="{prom_escape(interface)}",source="proc",aggregate_type="bond",'
            f'namespace_source="{prom_escape(namespace)}"}}'
        )
        info = (
            f'{{interface="{prom_escape(interface)}",alias="{prom_escape(alias)}",'
            f'aggregate_type="bond",link_state="{prom_escape(state)}"}}'
        )
        lines.extend([
            f"qnap_host_network_aggregate_receive_bytes_per_second{labels} {rx_rate:.6f}",
            f"qnap_host_network_aggregate_transmit_bytes_per_second{labels} {tx_rate:.6f}",
            f"qnap_host_network_aggregate_receive_bytes_total{labels} {rx}",
            f"qnap_host_network_aggregate_transmit_bytes_total{labels} {tx}",
            f"qnap_host_network_aggregate_speed_mbps{labels} {speed}",
            f"qnap_host_network_aggregate_info{info} 1",
        ])

    route_kind = interface_type(route_interface) if route_interface else "none"
    lines.append(
        f'qnap_host_network_route_info{{route_interface="{prom_escape(route_interface or "none")}",'
        f'interface_type="{prom_escape(route_kind)}"}} 1'
    )

    if not primary or primary not in current["network"]:
        return lines + [
            f'qnap_host_network_primary_receive_bytes_per_second{{interface="none",source="proc",namespace_source="{prom_escape(namespace)}",selection="physical_adapter"}} 0',
            f'qnap_host_network_primary_transmit_bytes_per_second{{interface="none",source="proc",namespace_source="{prom_escape(namespace)}",selection="physical_adapter"}} 0',
            f'qnap_host_network_primary_receive_bytes_total{{interface="none",source="proc",namespace_source="{prom_escape(namespace)}",selection="physical_adapter"}} 0',
            f'qnap_host_network_primary_transmit_bytes_total{{interface="none",source="proc",namespace_source="{prom_escape(namespace)}",selection="physical_adapter"}} 0',
            f'qnap_host_network_primary_counter_available{{interface="none",source="proc",namespace_source="{prom_escape(namespace)}",selection="physical_adapter"}} 0',
            f'qnap_host_network_summary_collector_up{{selection="physical_adapter",namespace_source="{prom_escape(namespace)}",primary_interface="none"}} 0',
        ]

    rx, tx, rx_rate, tx_rate = _network_rate(old, current, primary, interval)
    state = interface_state(primary)
    alias = interface_alias(primary)
    kind = interface_type(primary)
    speed = interface_speed(primary)
    link = 1 if state == "up" else 0
    adapter_index = physical.index(primary) + 1 if primary in physical else 0
    adapter_name = f"Adapter {adapter_index}" if adapter_index else primary
    base = (
        f'{{interface="{prom_escape(primary)}",source="proc",namespace_source="{prom_escape(namespace)}",'
        f'selection="physical_adapter"}}'
    )
    info = (
        f'{{interface="{prom_escape(primary)}",alias="{prom_escape(alias)}",adapter="{prom_escape(adapter_name)}",'
        f'interface_type="{prom_escape(kind)}",link_state="{prom_escape(state)}"}}'
    )
    summary = (
        f'{{selection="physical_adapter",namespace_source="{prom_escape(namespace)}",'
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


REFRESH_FUNCTION = '''def refresh_for_prometheus():
    global previous, cached_payload, last_prometheus_scrape_monotonic, last_success_timestamp
    # Reproduce the SunPanel/gopsutil sampling model: take two host snapshots
    # separated by a fixed one-second window. This prevents a manual refresh
    # immediately after an automatic refresh from producing a tiny delta window.
    old = snapshot()
    time.sleep(SAMPLE_WINDOW_SECONDS)
    current = snapshot()
    cached_payload = build_payload(old, current)
    previous = current
    last_prometheus_scrape_monotonic = current["monotonic"]
    last_success_timestamp = current["wall"]
    return cached_payload
'''


MANAGER_NETWORK_BLOCK = '''        system_info = sample("qnap_host_system_info")
        network_info = sample("qnap_host_network_primary_info")
        network = {
            "rx_bps": value("qnap_host_network_primary_receive_bytes_per_second"),
            "tx_bps": value("qnap_host_network_primary_transmit_bytes_per_second"),
            "speed_mbps": value("qnap_host_network_primary_speed_mbps"),
            "counter_available": value("qnap_host_network_primary_counter_available"),
            "interface": "",
            "alias": "",
            "adapter_name": "",
            "interface_type": "",
            "link_state": "",
            "selection": "physical_adapter",
        }
        if network_info:
            for key in ("interface", "alias", "interface_type", "link_state"):
                network[key] = network_info.labels.get(key, "")
            network["adapter_name"] = network_info.labels.get("adapter", "")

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
            network_adapters.append(row)
        network_adapters.sort(key=lambda row: (int(str(row.get("adapter", "0")).split()[-1]) if str(row.get("adapter", "")).split()[-1].isdigit() else 999, str(row.get("interface", ""))))

        network_aggregates = []
        for item in named_samples("qnap_host_network_aggregate_receive_bytes_per_second"):
            interface = item.labels.get("interface", "")
            row = dict(item.labels)
            row["rx_bps"] = item.value
            row["tx_bps"] = value("qnap_host_network_aggregate_transmit_bytes_per_second", {"interface": interface})
            row["speed_mbps"] = value("qnap_host_network_aggregate_speed_mbps", {"interface": interface})
            info = sample("qnap_host_network_aggregate_info", {"interface": interface})
            if info:
                row.update(info.labels)
            network_aggregates.append(row)
        network_aggregates.sort(key=lambda row: str(row.get("interface", "")))

'''


NETWORK_CARD_OLD = '''          <article class="overview-card">
            <div class="overview-title"><span>网络流量</span></div>
            <strong>↓ {{ formatRate(summary?.network?.rx_bps) }}</strong>
            <div class="kv-list"><div><span>当前上传</span><b>↑ {{ formatRate(summary?.network?.tx_bps) }}</b></div><div><span>主接口</span><b>{{ summary?.network?.alias || summary?.network?.interface || '—' }}</b></div><div><span>链路速率</span><b>{{ summary?.network?.speed_mbps ? `${formatNumber(summary.network.speed_mbps,0)} Mbps` : '—' }}</b></div></div>
          </article>'''

NETWORK_CARD_NEW = '''          <article class="overview-card">
            <div class="overview-title"><span>网络流量</span><small>物理 Adapter</small></div>
            <strong>↓ {{ formatRate(summary?.network?.rx_bps) }}</strong>
            <div class="kv-list"><div><span>当前上传</span><b>↑ {{ formatRate(summary?.network?.tx_bps) }}</b></div><div><span>主接口</span><b>{{ summary?.network?.adapter_name || summary?.network?.alias || summary?.network?.interface || '—' }} · {{ summary?.network?.interface || '—' }}</b></div><div><span>链路速率</span><b>{{ summary?.network?.speed_mbps ? `${formatNumber(summary.network.speed_mbps,0)} Mbps` : '—' }}</b></div></div>
          </article>'''

NETWORK_PANEL_OLD = '''        <section class="panel"><div class="panel-title"><h2>网络上传与下载趋势</h2><span>默认路由实际接口，不重复汇总 Bridge/Bond 层级</span></div><div ref="realtimeNetworkEl" class="chart"></div></section>'''

NETWORK_PANEL_NEW = '''        <section class="panel"><div class="panel-title"><h2>网络上传与下载趋势</h2><span>主物理 Adapter · 1 秒速率采样；qvs/docker/veth 不作为主网络</span></div><div ref="realtimeNetworkEl" class="chart"></div>
          <div class="table-wrap"><table><thead><tr><th>QTS 对应</th><th>接口</th><th>状态</th><th>链路</th><th>当前下载</th><th>当前上传</th></tr></thead><tbody>
            <tr v-for="(row, i) in summary?.network_adapters || []" :key="`${row.interface}-${i}`"><td>{{ row.adapter || `Adapter ${i+1}` }}</td><td>{{ row.interface }}</td><td>{{ row.link_state || (row.link_up ? 'up' : 'down') }}</td><td>{{ row.speed_mbps ? `${formatNumber(row.speed_mbps,0)} Mbps` : '—' }}</td><td>↓ {{ formatRate(row.rx_bps) }}</td><td>↑ {{ formatRate(row.tx_bps) }}</td></tr>
          </tbody></table></div><div v-if="!summary?.network_adapters?.length" class="empty">当前未识别到物理网络 Adapter，主网络将回退到可用接口。</div>
          <details v-if="summary?.network_aggregates?.length" class="hardware-details"><summary>查看 Bond / Trunk 聚合接口</summary><div class="table-wrap"><table><thead><tr><th>聚合接口</th><th>状态</th><th>当前下载</th><th>当前上传</th></tr></thead><tbody><tr v-for="(row, i) in summary.network_aggregates" :key="`${row.interface}-${i}`"><td>{{ row.interface }}</td><td>{{ row.link_state || '—' }}</td><td>↓ {{ formatRate(row.rx_bps) }}</td><td>↑ {{ formatRate(row.tx_bps) }}</td></tr></tbody></table></div></details>
        </section>'''


def patch_realtime(text: str) -> str:
    if VERSION_TO in text and "sunpanel_gopsutil_1s" in text:
        return text
    text = replace_once(
        text,
        'EXPORTER_VERSION = os.environ.get("QNAP_REALTIME_EXPORTER_VERSION", "8.16")\n',
        'EXPORTER_VERSION = os.environ.get("QNAP_REALTIME_EXPORTER_VERSION", "8.16")\nSAMPLE_WINDOW_SECONDS = max(0.2, min(2.0, float(os.environ.get("QNAP_REALTIME_SAMPLE_SECONDS", "1"))))\n',
        "realtime sample window",
    )
    text = replace_between(text, "def parse_cpu():", "def parse_network():", PARSE_CPU, "parse_cpu")
    text = replace_between(text, "def cpu_lines(old, current):", "def network_lines(old, current, interval):", CPU_LINES, "cpu_lines")
    text = replace_between(text, "def network_lines(old, current, interval):", "def system_lines():", NETWORK_LINES, "network_lines")
    text = replace_between(text, "def refresh_for_prometheus():", "\n\nclass Handler", REFRESH_FUNCTION, "refresh function")
    return text.replace(VERSION_FROM, VERSION_TO)


def patch_manager(text: str) -> str:
    if '"network_adapters": network_adapters' in text:
        return text
    text = replace_once(
        text,
        '        "qnap_host_network_primary_transmit_bytes_total",\n',
        '        "qnap_host_network_primary_transmit_bytes_total",\n        "qnap_host_network_adapter_receive_bytes_total",\n        "qnap_host_network_adapter_transmit_bytes_total",\n        "qnap_host_network_aggregate_receive_bytes_total",\n        "qnap_host_network_aggregate_transmit_bytes_total",\n',
        "manager counter persistence exclusions",
    )
    text = replace_between(
        text,
        '        system_info = sample("qnap_host_system_info")',
        '        pcie_devices = []',
        MANAGER_NETWORK_BLOCK,
        "manager network summary",
    )
    text = replace_once(
        text,
        '            "network_interface_mbps": network["speed_mbps"],\n',
        '            "network_interface_mbps": network["speed_mbps"],\n            "network_adapters": network_adapters,\n            "network_aggregates": network_aggregates,\n',
        "manager network return",
    )
    return text


def patch_frontend(text: str) -> str:
    if "主物理 Adapter · 1 秒速率采样" in text:
        return text
    text = replace_once(text, NETWORK_CARD_OLD, NETWORK_CARD_NEW, "frontend network overview")
    text = replace_once(text, NETWORK_PANEL_OLD, NETWORK_PANEL_NEW, "frontend network panel")
    text = replace_once(
        text,
        '<span class="sample-stamp">最后实时采样：{{ formatTime(lastCoreRefreshAt) }} · 周期约 5 秒</span>',
        '<span class="sample-stamp">最后实时采样：{{ formatTime(lastCoreRefreshAt) }} · 页面约 5 秒刷新 · CPU/网络 1 秒采样窗口</span>',
        "frontend realtime sample description",
    )
    return text


def patch_versions() -> None:
    version_files = [
        "Dockerfile",
        "docker-compose.yml",
        "frontend/package.json",
        ".github/workflows/build-and-push.yml",
    ]
    for path in version_files:
        text = read(path)
        if VERSION_FROM in text:
            text = text.replace(VERSION_FROM, VERSION_TO)
        write(path, text)

    dockerfile = read("Dockerfile")
    if "QNAP_REALTIME_SAMPLE_SECONDS" not in dockerfile:
        dockerfile = replace_once(
            dockerfile,
            "    QNAP_REALTIME_EXPORTER_PORT=9277 \\\n",
            "    QNAP_REALTIME_EXPORTER_PORT=9277 \\\n    QNAP_REALTIME_SAMPLE_SECONDS=1 \\\n",
            "Dockerfile realtime sample env",
        )
        write("Dockerfile", dockerfile)

    compose = read("docker-compose.yml")
    if "QNAP_REALTIME_SAMPLE_SECONDS" not in compose:
        compose = replace_once(
            compose,
            '      QNAP_COOKIE_SECURE: "false"\n',
            '      QNAP_COOKIE_SECURE: "false"\n\n      # SunPanel/gopsutil 风格：CPU 与主网络使用 1 秒真实采样窗口。\n      QNAP_REALTIME_SAMPLE_SECONDS: "1"\n',
            "Compose realtime sample env",
        )
        write("docker-compose.yml", compose)


def check_state() -> tuple[str, list[str]]:
    problems = []
    required = [
        "exporters/qnap-realtime-exporter/qnap-realtime-exporter.py",
        "app/collectors/manager.py",
        "frontend/src/App.vue",
        "Dockerfile",
        "docker-compose.yml",
        "frontend/package.json",
        ".github/workflows/build-and-push.yml",
    ]
    for path in required:
        if not (ROOT / path).exists():
            problems.append(f"missing {path}")
    if problems:
        return "invalid", problems

    realtime = read("exporters/qnap-realtime-exporter/qnap-realtime-exporter.py")
    manager = read("app/collectors/manager.py")
    frontend = read("frontend/src/App.vue")
    if "sunpanel_gopsutil_1s" in realtime and '"network_adapters": network_adapters' in manager and "主物理 Adapter · 1 秒速率采样" in frontend:
        return "applied", []
    if VERSION_FROM not in read("Dockerfile"):
        problems.append(f"Dockerfile is not {VERSION_FROM}; switch to the Alpha.3 branch before applying")
    for marker, text, label in [
        ("def cpu_lines(old, current):", realtime, "Alpha.3 realtime CPU function"),
        ("def network_lines(old, current, interval):", realtime, "Alpha.3 realtime network function"),
        ('network_info = sample("qnap_host_network_primary_info")', manager, "Alpha.3 manager network block"),
        (NETWORK_CARD_OLD, frontend, "Alpha.3 frontend network card"),
        (NETWORK_PANEL_OLD, frontend, "Alpha.3 frontend network panel"),
    ]:
        if marker not in text:
            problems.append(f"missing expected marker: {label}")
    return ("ready" if not problems else "invalid"), problems


def apply() -> None:
    state, problems = check_state()
    if state == "applied":
        print("Alpha.4 fix is already applied.")
        return
    if state != "ready":
        raise RuntimeError("Cannot apply Alpha.4 fix:\n- " + "\n- ".join(problems))

    write("exporters/qnap-realtime-exporter/qnap-realtime-exporter.py", patch_realtime(read("exporters/qnap-realtime-exporter/qnap-realtime-exporter.py")))
    write("app/collectors/manager.py", patch_manager(read("app/collectors/manager.py")))
    write("frontend/src/App.vue", patch_frontend(read("frontend/src/App.vue")))
    patch_versions()
    print("Applied QNAP Monitoring 9.0.0-alpha.4 SunPanel-style CPU + physical Adapter network fix.")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if not args.check and not args.apply:
        parser.error("choose --check or --apply")
    if args.check:
        state, problems = check_state()
        print(f"State: {state}")
        print("CPU: SunPanel/gopsutil-compatible 1-second host /proc/stat sampling")
        print("Network: physical Adapters first; Bond/Trunk separate; qvs/docker/veth excluded from main view")
        if problems:
            for problem in problems:
                print(f"- {problem}")
        return 0 if state in {"ready", "applied"} else 1
    apply()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
