from __future__ import annotations

import asyncio
import time
import urllib.request
from dataclasses import dataclass, field
from typing import Callable

from app.metrics import MetricSample, first_matching, parse_prometheus_text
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
    sample_count: int = 0
    latency_ms: int = 0


DEFAULT_TARGETS = [
    CollectorTarget("qnap", "http://127.0.0.1:9273/metrics", 10, 6.0),
    CollectorTarget("host", "http://127.0.0.1:9274/metrics", 30, 10.0),
    CollectorTarget("realtime", "http://127.0.0.1:9277/metrics", 5, 3.0),
    CollectorTarget("process", "http://127.0.0.1:9276/metrics", 60, 8.0),
    CollectorTarget("pcie", "http://127.0.0.1:9275/metrics", 30, 12.0),
    CollectorTarget("fan", "http://127.0.0.1:9278/metrics", 10, 6.0),
]


def should_persist(sample: MetricSample) -> bool:
    name = sample.name
    if name.endswith(("_build_info", "_last_success_timestamp_seconds", "_sample_timestamp_seconds")):
        return False
    if name in {
        "qnap_process_rss_bytes",
        "qnap_process_thread_count",
        "qnap_host_network_primary_receive_bytes_total",
        "qnap_host_network_primary_transmit_bytes_total",
    }:
        return False
    if name.startswith("qnap_process_"):
        return name in {"qnap_process_cpu_percent", "qnap_process_memory_percent"}
    return name.startswith("qnap_")


class CollectorManager:
    def __init__(self, metrics_db: MetricsDB, mode_provider: Callable[[], str]):
        self.metrics_db = metrics_db
        self.mode_provider = mode_provider
        self.latest: dict[tuple[str, tuple[tuple[str, str], ...]], MetricSample] = {}
        self.status: dict[str, CollectorStatus] = {target.name: CollectorStatus() for target in DEFAULT_TARGETS}
        self._lock = asyncio.Lock()
        self._tasks: list[asyncio.Task] = []
        self.started_at = int(time.time())

    async def start(self) -> None:
        if self._tasks:
            return
        self._tasks = [asyncio.create_task(self._loop(target), name=f"collector-{target.name}") for target in DEFAULT_TARGETS]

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

    async def _loop(self, target: CollectorTarget) -> None:
        await asyncio.sleep(min(1.0, target.interval / 10))
        while True:
            started = time.monotonic()
            try:
                text = await asyncio.to_thread(self._fetch_sync, target)
                samples = parse_prometheus_text(text)
                now = int(time.time())
                async with self._lock:
                    for sample in samples:
                        key = (sample.name, tuple(sorted(sample.labels.items())))
                        self.latest[key] = sample
                elapsed = int((time.monotonic() - started) * 1000)
                state = self.status[target.name]
                state.ok = True
                state.last_success = now
                state.last_error = ""
                state.sample_count = len(samples)
                state.latency_ms = elapsed
                if self.mode_provider() == "full":
                    persistent = [sample for sample in samples if should_persist(sample)]
                    if persistent:
                        await asyncio.to_thread(self.metrics_db.write_batch, persistent, now)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                state = self.status[target.name]
                state.ok = False
                state.last_error = str(exc)[:300]
                state.latency_ms = int((time.monotonic() - started) * 1000)
            elapsed = time.monotonic() - started
            await asyncio.sleep(max(0.5, target.interval - elapsed))

    async def snapshot(self) -> list[MetricSample]:
        async with self._lock:
            return list(self.latest.values())

    async def summary(self) -> dict:
        samples = await self.snapshot()

        def value(name: str, labels: dict[str, str] | None = None):
            item = first_matching(samples, name, labels)
            return item.value if item else None

        disks = [
            {"temperature": sample.value, **sample.labels}
            for sample in samples
            if sample.name == "qnap_disk_temperature_celsius" and sample.value > 0
        ]
        fans = [
            {"rpm": sample.value, **sample.labels}
            for sample in samples
            if sample.name == "qnap_fan_speed_rpm" and sample.value > 0
        ]
        processes: dict[tuple[str, str], dict] = {}
        for sample in samples:
            if sample.name not in {"qnap_process_cpu_percent", "qnap_process_memory_percent"}:
                continue
            key = (sample.labels.get("pid", ""), sample.labels.get("process", ""))
            row = processes.setdefault(key, dict(sample.labels))
            if sample.name.endswith("cpu_percent"):
                row["cpu_percent"] = sample.value
            else:
                row["memory_percent"] = sample.value
        process_rows = sorted(processes.values(), key=lambda row: float(row.get("cpu_percent", 0)), reverse=True)

        hardware = []
        for sample in samples:
            lowered = sample.name.lower()
            if not any(token in lowered for token in ("pcie", "gpu", "nvme")):
                continue
            if any(token in lowered for token in ("collector_up", "build_info", "last_success")):
                continue
            if sample.value == 0 and sample.name.endswith(("_present", "_up")):
                continue
            hardware.append({"metric": sample.name, "value": sample.value, "labels": sample.labels})
        hardware = hardware[:40]

        return {
            "cpu_percent": value("qnap_host_cpu_usage_percent", {"cpu": "total"}),
            "memory_percent": value("qnap_host_memory_used_percent"),
            "memory_used_bytes": value("qnap_host_memory_used"),
            "memory_total_bytes": value("qnap_host_memory_total"),
            "network_rx_bps": value("qnap_host_network_primary_receive_bytes_per_second"),
            "network_tx_bps": value("qnap_host_network_primary_transmit_bytes_per_second"),
            "network_interface_mbps": value("qnap_host_network_primary_speed_mbps"),
            "storage_used_percent": value("qnap_host_disk_used_percent"),
            "storage_used_bytes": value("qnap_host_disk_used"),
            "storage_total_bytes": value("qnap_host_disk_total"),
            "system_temperature": value("qnap_system_system_temperature_celsius"),
            "cpu_temperature": value("qnap_system_cpu_temperature_celsius"),
            "uptime_seconds": value("qnap_host_system_uptime_seconds"),
            "load1": value("qnap_host_system_load1"),
            "disks": disks,
            "fans": fans,
            "processes": process_rows[:15],
            "hardware": hardware,
            "collectors": {
                name: {
                    "ok": state.ok,
                    "last_success": state.last_success,
                    "last_error": state.last_error,
                    "sample_count": state.sample_count,
                    "latency_ms": state.latency_ms,
                }
                for name, state in self.status.items()
            },
            "sample_metric_count": len(samples),
            "server_time": int(time.time()),
        }
