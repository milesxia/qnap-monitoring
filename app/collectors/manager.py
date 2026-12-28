from __future__ import annotations

import asyncio
import re
import socket
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from dataclasses import dataclass
from typing import Callable

from app.metrics import MetricSample, first_matching, parse_prometheus_text
from app.services.host_figures import HostFigures
from app.services.nas_sysinfo import NasSysinfo
from app.services.pci_names import with_names
from app.storage.metrics_db import MetricsDB


@dataclass(frozen=True)
class CollectorTarget:
    name: str
    url: str
    interval: int
    timeout: float


@dataclass
class CollectorStatus:
    ok: bool = False
    last_success: int = 0
    last_error: str = ""
    last_error_detail: str = ""
    sample_count: int = 0
    latency_ms: int = 0

    def failed(self, exc: BaseException, target: "CollectorTarget | None" = None) -> None:
        self.ok = False
        self.last_error = describe_collector_error(exc, target)
        self.last_error_detail = f"{type(exc).__name__}: {exc}"[:300]

    def succeeded(self) -> None:
        self.ok = True
        self.last_error = ""
        self.last_error_detail = ""


def describe_collector_error(exc: BaseException, target: "CollectorTarget | None" = None) -> str:
    """A sentence for the dashboard; the exception itself stays in last_error_detail."""
    port = ""
    if target is not None:
        port = urllib.parse.urlsplit(target.url).port or ""
    reason = exc.reason if isinstance(exc, urllib.error.URLError) and not isinstance(exc, urllib.error.HTTPError) else exc
    if isinstance(exc, subprocess.TimeoutExpired):
        return "采集脚本运行超时。"
    if isinstance(exc, subprocess.CalledProcessError):
        return f"采集脚本出错（退出码 {exc.returncode}）。"
    if isinstance(exc, urllib.error.HTTPError):
        return f"采集程序返回了 HTTP {exc.code}。"
    if isinstance(reason, ConnectionRefusedError):
        return f"采集程序没有运行（端口 {port} 拒绝连接）。" if port else "采集程序没有运行（连接被拒绝）。"
    if isinstance(reason, (TimeoutError, socket.timeout)) or "timed out" in str(reason):
        return f"采集程序没有在 {target.timeout:g} 秒内响应。" if target is not None else "采集程序响应超时。"
    if isinstance(exc, (ValueError, UnicodeError)):
        return "采集程序返回的数据无法解析。"
    if isinstance(exc, RuntimeError):
        return "采集脚本没有返回可用的数据。"
    if isinstance(exc, OSError):
        return "无法连接采集程序。"
    return "采集失败。"


# Keep the V8.17 exporter responsibilities and collection cadence. V9 only
# consumes the exporter output differently; it does not replace the QNAP data
# acquisition paths with model-specific logic.
# About ten minutes at the realtime target's five-second pace.
RECENT_POINTS = 120
# A card can report its temperature in more than one place; the last one here wins.
CARD_TEMPERATURES = ("qnap_pcie_sensor_temperature_celsius", "qnap_pcie_storage_temperature_celsius", "qnap_pcie_gpu_temperature_celsius")

DEFAULT_TARGETS = [
    CollectorTarget("qnap", "http://127.0.0.1:9273/metrics", 10, 6.0),
    CollectorTarget("host", "http://127.0.0.1:9274/metrics", 30, 10.0),
    CollectorTarget("realtime", "http://127.0.0.1:9277/metrics", 5, 3.0),
    CollectorTarget("process", "http://127.0.0.1:9276/metrics", 60, 8.0),
    CollectorTarget("pcie", "http://127.0.0.1:9275/metrics", 30, 12.0),
    CollectorTarget("fan", "http://127.0.0.1:9278/metrics", 10, 6.0),
]


def should_persist(sample: MetricSample) -> bool:
    """Select the metrics kept as history without changing exporter acquisition."""
    name = sample.name
    if name.endswith(("_build_info", "_last_success_timestamp_seconds", "_sample_timestamp_seconds")):
        return False
    # These are useful as current-state detail but create high-cardinality or
    # counter-heavy history with little value in the V9 dashboard.
    if name in {
        "qnap_process_rss_bytes",
        "qnap_process_thread_count",
        "qnap_host_network_primary_receive_bytes_total",
        "qnap_host_network_primary_transmit_bytes_total",
        "qnap_host_network_adapter_receive_bytes_total",
        "qnap_host_network_adapter_transmit_bytes_total",
        "qnap_host_network_aggregate_receive_bytes_total",
        "qnap_host_network_aggregate_transmit_bytes_total",
    }:
        return False
    if name.startswith("qnap_process_"):
        return name in {"qnap_process_cpu_percent", "qnap_process_memory_percent"}
    return name.startswith("qnap_")


class CollectorManager:
    def __init__(self, metrics_db: MetricsDB, recording: Callable[[], bool], figures: HostFigures | None = None):
        self.metrics_db = metrics_db
        self.recording = recording
        self.figures = figures or HostFigures(reader=lambda: None)
        # Which series each exporter sent last, so that what it no longer sends is dropped:
        # a finished process must not stay in the list with the CPU it once used.
        self._sent: dict[str, set] = {}
        self.sysinfo = NasSysinfo()
        self.latest: dict[tuple[str, tuple[tuple[str, str], ...]], MetricSample] = {}
        self.status: dict[str, CollectorStatus] = {target.name: CollectorStatus() for target in DEFAULT_TARGETS}
        self._lock = asyncio.Lock()
        self._tasks: list[asyncio.Task] = []
        self.started_at = int(time.time())
        self._counter_state: dict[tuple[str, tuple[tuple[str, str], ...]], tuple[float, float]] = {}
        self._manual_refresh_lock = asyncio.Lock()
        # The last minutes in memory, so charts are full the moment a page opens,
        # with or without saved history.
        self.recent: deque[dict] = deque(maxlen=RECENT_POINTS)

    async def start(self) -> None:
        if self._tasks:
            return
        self._tasks = [asyncio.create_task(self._loop(target), name=f"collector-{target.name}") for target in DEFAULT_TARGETS]
        self._tasks.append(asyncio.create_task(self._compare_loop(), name="collector-compare"))
        self._tasks.append(asyncio.create_task(self._sysinfo_loop(), name="collector-sysinfo"))

    async def stop(self) -> None:
        tasks = list(self._tasks)
        self._tasks.clear()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def _fetch_sync(self, target: CollectorTarget) -> str:
        request = urllib.request.Request(target.url, headers={"User-Agent": "qnap-monitoring-v9"})
        with urllib.request.urlopen(request, timeout=target.timeout) as response:
            return response.read().decode("utf-8", errors="replace")

    @staticmethod
    def _parse_memory_output(text: str) -> list[MetricSample]:
        """Parse the existing V8.17 qnap-host-memory.sh line protocol output.

        The acquisition logic remains in qnap-host-memory.sh. This parser only
        maps its already-computed fields into the same metric names Telegraf
        exposes, so a manual refresh can update memory immediately.
        """
        wanted = {
            "total", "available", "used", "used_percent", "free",
            "cached", "buffered", "kernel_available", "arc_size",
            "arc_evictable", "arc_display",
        }
        for raw in text.splitlines():
            line = raw.strip()
            if not line.startswith("qnap_host_memory,") or " " not in line:
                continue
            head, field_text = line.split(" ", 1)
            labels: dict[str, str] = {}
            for token in head.split(",")[1:]:
                if "=" not in token:
                    continue
                key, value = token.split("=", 1)
                labels[key] = value.replace("\\ ", " ").replace("\\,", ",").replace("\\=", "=")
            samples: list[MetricSample] = []
            for token in field_text.split(","):
                if "=" not in token:
                    continue
                field, raw_value = token.split("=", 1)
                if field not in wanted:
                    continue
                value_text = raw_value.rstrip("iu")
                try:
                    value = float(value_text)
                except ValueError:
                    continue
                samples.append(MetricSample(f"qnap_host_memory_{field}", dict(labels), value))
            if samples:
                return samples
        raise RuntimeError("qnap-host-memory.sh returned no usable memory metrics")

    def _refresh_memory_sync(self) -> list[MetricSample]:
        completed = subprocess.run(
            ["/bin/sh", "/usr/local/bin/qnap-host-memory.sh"],
            check=True,
            capture_output=True,
            text=True,
            timeout=8,
        )
        return self._parse_memory_output(completed.stdout)

    async def _merge_samples(self, samples: list[MetricSample], source: str) -> None:
        async with self._lock:
            fresh = {(sample.name, tuple(sorted(sample.labels.items()))): sample for sample in samples}
            for key in self._sent.get(source, set()) - fresh.keys():
                self.latest.pop(key, None)
            if source == "host":
                # Direct readings made before this exporter's first answer carry no labels.
                for name in {key[0] for key in fresh if key[0].startswith("qnap_host_memory_")}:
                    if (name, ()) not in fresh:
                        self.latest.pop((name, ()), None)
            self._sent[source] = set(fresh)
            self.latest.update(fresh)

    async def _refresh_memory(self) -> None:
        """Memory is read together with the CPU; the host exporter only runs every 30 seconds."""
        memory = await asyncio.to_thread(self.figures.memory)
        if memory:
            await self._merge_manual_memory_samples([MetricSample(f"qnap_host_memory_{key}", {}, value) for key, value in memory.items()])

    async def _merge_manual_memory_samples(self, samples: list[MetricSample]) -> None:
        """Update the existing Telegraf memory series instead of creating duplicates.

        Telegraf adds tags such as host to the Prometheus series. The direct
        V8.17 memory script does not know those output-only tags, so preserve
        them when replacing the current values.
        """
        async with self._lock:
            for sample in samples:
                matching_keys = [
                    key
                    for key, current in self.latest.items()
                    if current.name == sample.name
                    and all(current.labels.get(label) == value for label, value in sample.labels.items())
                ]
                if matching_keys:
                    for key in matching_keys:
                        current = self.latest[key]
                        self.latest[key] = MetricSample(sample.name, dict(current.labels), sample.value)
                    continue
                key = (sample.name, tuple(sorted(sample.labels.items())))
                self.latest[key] = sample

    async def refresh_core(self) -> dict:
        """Immediately refresh CPU/network plus memory without changing V8.17 sources."""
        async with self._manual_refresh_lock:
            result = {"realtime": False, "memory": False, "errors": [], "sampled_at": int(time.time())}

            realtime = next(target for target in DEFAULT_TARGETS if target.name == "realtime")
            started = time.monotonic()
            try:
                realtime_text = await asyncio.to_thread(self._fetch_sync, realtime)
                realtime_samples = self.figures.apply(parse_prometheus_text(realtime_text))
                await self._merge_samples(realtime_samples, "realtime")
                now = int(time.time())
                state = self.status["realtime"]
                state.succeeded()
                state.last_success = now
                state.sample_count = len(realtime_samples)
                state.latency_ms = int((time.monotonic() - started) * 1000)
                if self.recording():
                    persistent = [sample for sample in realtime_samples if should_persist(sample)]
                    if persistent:
                        await asyncio.to_thread(self.metrics_db.write_batch, persistent, now)
                result["realtime"] = True
            except Exception as exc:
                state = self.status["realtime"]
                state.failed(exc, realtime)
                state.latency_ms = int((time.monotonic() - started) * 1000)
                result["errors"].append(f"realtime: {exc}")

            try:
                memory_samples = await asyncio.to_thread(self._refresh_memory_sync)
                await self._merge_manual_memory_samples(await asyncio.to_thread(self.figures.apply, memory_samples))
                # Full history continues to use the regular host Telegraf series
                # every 30 seconds, avoiding a second label set from manual reads.
                result["memory"] = True
            except Exception as exc:
                # Do not fail CPU/network refresh just because the optional
                # immediate memory script invocation failed. The regular host
                # collector continues to refresh memory on its normal cadence.
                result["errors"].append(f"memory: {exc}")

            if not result["realtime"]:
                raise RuntimeError("; ".join(result["errors"]) or "realtime refresh failed")

            data = await self.summary()
            data["manual_refresh"] = result
            return data

    def _derive_pcie_rates(self, samples: list[MetricSample], monotonic_now: float) -> list[MetricSample]:
        """Convert V8.17 PCIe cumulative counters to display rates without changing acquisition.

        The PCIe exporter still reads the same host sysfs counters. V8.17 used
        Prometheus rate() in Grafana; V9 performs the equivalent delta/time
        transform after scraping so realtime and Full history can use it.
        """
        rate_map = {
            "qnap_pcie_nic_receive_bytes_total": ("qnap_pcie_nic_receive_bits_per_second", 8.0),
            "qnap_pcie_nic_transmit_bytes_total": ("qnap_pcie_nic_transmit_bits_per_second", 8.0),
            "qnap_pcie_storage_read_bytes_total": ("qnap_pcie_storage_read_bytes_per_second", 1.0),
            "qnap_pcie_storage_write_bytes_total": ("qnap_pcie_storage_write_bytes_per_second", 1.0),
        }
        derived: list[MetricSample] = []
        for item in samples:
            spec = rate_map.get(item.name)
            if not spec:
                continue
            key = (item.name, tuple(sorted(item.labels.items())))
            previous = self._counter_state.get(key)
            self._counter_state[key] = (item.value, monotonic_now)
            if not previous:
                continue
            previous_value, previous_time = previous
            elapsed = monotonic_now - previous_time
            if elapsed <= 0 or item.value < previous_value:
                continue
            derived_name, multiplier = spec
            derived.append(MetricSample(derived_name, dict(item.labels), (item.value - previous_value) * multiplier / elapsed))
        return derived

    async def _loop(self, target: CollectorTarget) -> None:
        await asyncio.sleep(min(1.0, target.interval / 10))
        while True:
            started = time.monotonic()
            try:
                text = await asyncio.to_thread(self._fetch_sync, target)
                samples = parse_prometheus_text(text)
                if target.name == "pcie":
                    samples = with_names(samples)
                    samples.extend(self._derive_pcie_rates(samples, time.monotonic()))
                if target.name in ("realtime", "host"):
                    samples = await asyncio.to_thread(self.figures.apply, samples)
                now = int(time.time())
                await self._merge_samples(samples, target.name)
                if target.name == "realtime":
                    await self._refresh_memory()
                    await self._remember(now)
                elapsed = int((time.monotonic() - started) * 1000)
                state = self.status[target.name]
                state.succeeded()
                state.last_success = now
                state.sample_count = len(samples)
                state.latency_ms = elapsed
                if self.recording():
                    persistent = [sample for sample in samples if should_persist(sample)]
                    if persistent:
                        await asyncio.to_thread(self.metrics_db.write_batch, persistent, now)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                state = self.status[target.name]
                state.failed(exc, target)
                state.latency_ms = int((time.monotonic() - started) * 1000)
            elapsed = time.monotonic() - started
            await asyncio.sleep(max(0.5, target.interval - elapsed))

    def _has(self, name: str, source: str, **labels: str) -> bool:
        return any(key[0] == name and labels.items() <= dict(key[1]).items() for key in self._sent.get(source, set()))

    async def _sysinfo_loop(self) -> None:
        """With SNMP switched off, ask the NAS itself for temperatures, system fans and disks."""
        await asyncio.sleep(20)  # SNMP gets the first word
        while True:
            try:
                wanted = {"temperatures": not self._has("qnap_system_cpu_temperature_celsius", "qnap")
                          and not self._has("qnap_system_system_temperature_celsius", "qnap"),
                          "fans": not self._has("qnap_fan_speed_rpm", "fan", fan_type="system"),
                          "disks": not self._has("qnap_disk_temperature_celsius", "qnap"),
                          "inventory": not self._has("qnap_disk_inventory_capacity_bytes", "host")}
                samples = await asyncio.to_thread(lambda: self.sysinfo.read(**wanted))
                await self._merge_samples(samples, "sysinfo")
                persistent = [sample for sample in samples if should_persist(sample)]
                if persistent and self.recording():
                    await asyncio.to_thread(self.metrics_db.write_batch, persistent, int(time.time()))
            except asyncio.CancelledError:
                raise
            except Exception:
                pass  # an extra source; the page says which readings are missing
            await asyncio.sleep(30)

    async def _compare_loop(self) -> None:
        """Ask QTS for its own CPU and memory figures and learn how it counts them."""
        await asyncio.sleep(15)
        while True:
            try:
                point = self.recent[-1] if self.recent else {}
                await asyncio.to_thread(self.figures.observe, point.get("cpu_busy"), point.get("cpu_wait"))
            except asyncio.CancelledError:
                raise
            except Exception:
                self.figures.misses += 1
            await asyncio.sleep(self.figures.next_read())

    def cpu_average(self, seconds: int = 60) -> float | None:
        """Every reading covers its own five seconds, so their mean is the true average."""
        since = time.time() - seconds - 2
        values = [row["cpu"] for row in self.recent if row["ts"] > since and row["cpu"] is not None]
        return round(sum(values) / len(values), 1) if values else None

    async def snapshot(self) -> list[MetricSample]:
        async with self._lock:
            return list(self.latest.values())

    async def _remember(self, now: int) -> None:
        samples = await self.snapshot()

        def value(name: str, labels: dict[str, str] | None = None) -> float | None:
            item = first_matching(samples, name, labels)
            return round(item.value, 2) if item else None

        network = first_matching(samples, "qnap_host_network_primary_info", None)
        interface = {"interface": network.labels["interface"]} if network and network.labels.get("interface") else None
        fans = [item.value for item in samples if item.name == "qnap_fan_speed_rpm" and item.value > 0]
        self.recent.append({
            "ts": now,
            "cpu": value("qnap_host_cpu_usage_percent", {"cpu": "total"}),
            "cpu_busy": value("qnap_host_cpu_active_percent", {"cpu": "total"}),
            "cpu_wait": value("qnap_host_cpu_usage_including_iowait_percent", {"cpu": "total"}),
            "memory": value("qnap_host_memory_used_percent"),
            "rx": value("qnap_host_network_primary_receive_bytes_per_second", interface),
            "tx": value("qnap_host_network_primary_transmit_bytes_per_second", interface),
            "cpu_temp": value("qnap_system_cpu_temperature_celsius"),
            "system_temp": value("qnap_system_system_temperature_celsius"),
            "fan": round(max(fans)) if fans else None,
            # Every sensor under its own name, so that the monitor page's curves are full when it opens.
            "disks": {item.labels.get("disk_id", ""): round(item.value) for item in samples if item.name == "qnap_disk_temperature_celsius" and item.value > 0},
            "fans": {item.labels.get("fan_uid", ""): [item.labels.get("fan_name", ""), round(item.value)] for item in samples if item.name == "qnap_fan_speed_rpm" and item.value > 0},
            "cards": {item.labels.get("bdf", ""): [item.labels.get("model", ""), round(item.value)] for name in CARD_TEMPERATURES for item in samples if item.name == name and item.value > 0},
        })

    async def summary(self) -> dict:
        samples = await self.snapshot()

        def sample(name: str, labels: dict[str, str] | None = None) -> MetricSample | None:
            return first_matching(samples, name, labels)

        def value(name: str, labels: dict[str, str] | None = None):
            item = sample(name, labels)
            return item.value if item else None

        def named_samples(name: str) -> list[MetricSample]:
            return [item for item in samples if item.name == name]

        # V8.17 memory source and semantics: qnap-host-memory.sh through the
        # host Telegraf exporter. Labels identify QTS / QuTS hero mode.
        memory_probe = sample("qnap_host_memory_total")
        memory = {
            "percent": value("qnap_host_memory_used_percent"),
            "used_bytes": value("qnap_host_memory_used"),
            "available_bytes": value("qnap_host_memory_available"),
            "total_bytes": value("qnap_host_memory_total"),
            "mode": memory_probe.labels.get("mode", "") if memory_probe else "",
            "platform": memory_probe.labels.get("platform", "") if memory_probe else "",
        }

        # V8.17 storage overview source. Do not substitute qnap_host_disk_* for
        # these values: shared-folder summary intentionally deduplicates pools
        # and nested shares using the legacy QNAP-compatible scanner.
        storage_total = sample("qnap_shared_folder_summary_total_bytes", {"volume": "all"})
        storage_detecting = sample("qnap_shared_folder_summary_total_bytes", {"volume": "detecting"})
        storage_probe = storage_total or storage_detecting
        storage_ready = bool(storage_total and storage_total.value > 0)
        storage = {
            "ready": storage_ready,
            "state": "ready" if storage_ready else "detecting",
            "total_bytes": value("qnap_shared_folder_summary_total_bytes", {"volume": "all"}),
            "used_bytes": value("qnap_shared_folder_summary_used_bytes", {"volume": "all"}),
            "free_bytes": value("qnap_shared_folder_summary_free_bytes", {"volume": "all"}),
            "used_percent": value("qnap_shared_folder_summary_used_percent", {"volume": "all"}),
            "share_count": value("qnap_shared_folder_summary_share_count", {"volume": "all"}),
            "failed_count": value("qnap_shared_folder_summary_failed_count", {"volume": "all"}),
            "scan_success": value("qnap_shared_folder_summary_scan_success", {"volume": "all"}),
            "scan_timestamp": value("qnap_shared_folder_summary_scan_timestamp_seconds", {"volume": "all"}),
            "volume": storage_probe.labels.get("volume", "") if storage_probe else "",
        }

        # What is really used on each volume. Adding up the shared folders leaves out snapshots, apps and
        # system data, so it never matched Storage & Snapshots; it stays available as shares_bytes.
        volumes = []
        for item in named_samples("qnap_host_volume_total"):
            only = {"volume": item.labels.get("volume", "")}
            used, free = value("qnap_host_volume_used", only), value("qnap_host_volume_free", only)
            if not item.value or used is None:
                continue
            clean = {key: "" if item.labels.get(key) == "-" else item.labels.get(key, "") for key in ("volume", "name", "pool", "filesystem")}
            volumes.append({**clean, "total_bytes": item.value, "used_bytes": used, "free_bytes": free, "used_percent": round(used * 100 / item.value, 1)})
        volumes.sort(key=lambda row: [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", row["volume"])])
        storage["shares_bytes"] = storage["used_bytes"] if storage_ready else None
        if volumes:
            pools: dict[str, list[dict]] = {}
            for row in volumes:
                pools.setdefault(row["pool"] or row["volume"], []).append(row)
            used = sum(row["used_bytes"] for row in volumes)
            # The folders of one ZFS pool share its free space.
            free = sum(max(row["free_bytes"] or 0 for row in rows) for rows in pools.values())
            total = sum(rows[0]["total_bytes"] if not rows[0]["pool"] else sum(row["used_bytes"] for row in rows) + max(row["free_bytes"] or 0 for row in rows)
                        for rows in pools.values())
            storage.update({"ready": True, "state": "ready", "total_bytes": total, "used_bytes": used, "free_bytes": free,
                            "used_percent": used * 100 / total if total else None})
        shared_folders = []
        total_for_ratio = float(storage.get("total_bytes") or 0)
        for item in named_samples("qnap_shared_folder_usage_size_bytes"):
            row = dict(item.labels)
            row["size_bytes"] = item.value
            row["percent_of_total"] = (item.value * 100.0 / total_for_ratio) if total_for_ratio > 0 else None
            shared_folders.append(row)
        shared_folders.sort(key=lambda row: float(row.get("size_bytes") or 0), reverse=True)

        disk_inventory = []
        for item in named_samples("qnap_disk_inventory_capacity_bytes"):
            row = dict(item.labels)
            row["capacity_bytes"] = item.value
            disk_inventory.append(row)
        disk_inventory.sort(key=lambda row: str(row.get("disk_id", "")))

        disks = [
            {"temperature": item.value, **item.labels}
            for item in named_samples("qnap_disk_temperature_celsius")
            if item.value > 0
        ]
        disks.sort(key=lambda row: str(row.get("disk_id", "")))

        fans = [
            {"rpm": item.value, **item.labels}
            for item in named_samples("qnap_fan_speed_rpm")
            if item.value > 0
        ]
        fans.sort(key=lambda row: (row.get("fan_type", ""), row.get("fan_name", ""), row.get("fan_uid", "")))

        # Restore V8.17 process columns: CPU, memory %, RSS, thread count and
        # the exporter-provided user/state/command labels.
        process_metric_fields = {
            "qnap_process_cpu_percent": "cpu_percent",
            "qnap_process_memory_percent": "memory_percent",
            "qnap_process_rss_bytes": "rss_bytes",
            "qnap_process_thread_count": "thread_count",
        }
        processes: dict[tuple[str, str], dict] = {}
        for item in samples:
            field = process_metric_fields.get(item.name)
            if not field:
                continue
            key = (item.labels.get("pid", ""), item.labels.get("process", ""))
            row = processes.setdefault(key, dict(item.labels))
            row[field] = item.value
        process_rows = sorted(processes.values(), key=lambda row: float(row.get("cpu_percent", 0)), reverse=True)

        system_info = sample("qnap_host_system_info")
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

        pcie_devices = []
        for item in named_samples("qnap_pcie_device_snapshot_present"):
            if item.value <= 0 or item.labels.get("is_expansion") != "1":
                continue
            pcie_devices.append(dict(item.labels))
        pcie_devices.sort(key=lambda row: (row.get("slot", ""), row.get("category", ""), row.get("model", "")))
        # Parts of the mainboard, or cards nothing tells apart from them. Listed so that none goes missing.
        pcie_other = [dict(item.labels) for item in named_samples("qnap_pcie_device_snapshot_present")
                      if item.value > 0 and item.labels.get("is_expansion") == "0"]
        pcie_other.sort(key=lambda row: row.get("bdf", ""))

        hardware = []
        for item in samples:
            lowered = item.name.lower()
            if not any(token in lowered for token in ("pcie", "gpu", "nvme")):
                continue
            if any(token in lowered for token in ("collector_up", "build_info", "last_success")):
                continue
            if item.value == 0 and item.name.endswith(("_present", "_up")):
                continue
            hardware.append({"metric": item.name, "value": item.value, "labels": item.labels})
        hardware.sort(key=lambda row: (row["metric"], row["labels"].get("slot", ""), row["labels"].get("model", "")))

        collector_payload = {
            name: {
                "ok": state.ok,
                "last_success": state.last_success,
                "last_error": state.last_error,
                "last_error_detail": state.last_error_detail,
                "sample_count": state.sample_count,
                "latency_ms": state.latency_ms,
            }
            for name, state in self.status.items()
        }
        core_collectors_ok = all(self.status[name].ok for name in ("qnap", "host", "realtime"))

        cpu_percent = value("qnap_host_cpu_usage_percent", {"cpu": "total"})
        system_temperature = value("qnap_system_system_temperature_celsius")
        cpu_temperature = value("qnap_system_cpu_temperature_celsius")
        uptime_seconds = value("qnap_host_system_uptime_seconds")

        return {
            "cpu_percent": cpu_percent,
            "cpu_average_percent": self.cpu_average(),
            "load1": value("qnap_host_system_load1"),
            "load5": value("qnap_host_system_load5"),
            "load15": value("qnap_host_system_load15"),
            "memory": memory,
            # Compatibility keys used by the first V9 frontend/API clients.
            "memory_percent": memory["percent"],
            "memory_used_bytes": memory["used_bytes"],
            "memory_available_bytes": memory["available_bytes"],
            "memory_total_bytes": memory["total_bytes"],
            "network": network,
            "network_rx_bps": network["rx_bps"],
            "network_tx_bps": network["tx_bps"],
            "network_interface_mbps": network["speed_mbps"],
            "network_adapters": network_adapters,
            "network_aggregates": network_aggregates,
            "storage": storage,
            "volumes": volumes,
            "storage_used_percent": storage["used_percent"],
            "storage_used_bytes": storage["used_bytes"],
            "storage_free_bytes": storage["free_bytes"],
            "storage_total_bytes": storage["total_bytes"],
            "storage_share_count": storage["share_count"],
            "system_temperature": system_temperature,
            "cpu_temperature": cpu_temperature,
            "uptime_seconds": uptime_seconds,
            "device": {
                "hostname": system_info.labels.get("hostname", "") if system_info else "",
                "model": system_info.labels.get("model", "") if system_info else "",
            },
            "disks": disks,
            "disk_inventory": disk_inventory,
            "shared_folders": shared_folders,
            "fans": fans,
            "processes": process_rows[:15],
            "pcie_devices": pcie_devices,
            "pcie_other": pcie_other,
            "hardware": hardware[:120],
            "capabilities": {
                "pcie": bool(pcie_devices),
                "gpu": any("gpu" in item["metric"].lower() for item in hardware),
                "accelerator": any(
                    "accelerator" in item["metric"].lower()
                    or "accelerator" in item["labels"].get("category", "").lower()
                    for item in hardware
                ),
                "nvme": any(
                    any(token in item["metric"].lower() for token in ("nvme", "pcie_storage"))
                    or any(token in item["labels"].get("category", "").lower() for token in ("nvme", "qm2"))
                    for item in hardware
                ),
            },
            "collectors": collector_payload,
            "core_collectors_ok": core_collectors_ok,
            "sample_metric_count": len(samples),
            "realtime_sample_timestamp": value("qnap_realtime_sample_timestamp_seconds"),
            "realtime_sample_interval": value("qnap_realtime_effective_scrape_interval_seconds"),
            "server_time": int(time.time()),
        }
