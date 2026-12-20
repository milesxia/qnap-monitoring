"""Host CPU, memory, disk and network of remote nodes.

Agent nodes report these in every heartbeat. SSH nodes are read with one
`cat` of a few /proc files (and `df`) over a connection the panel already has
open, so nodes are only sampled while someone looks: QTS writes every SSH
login to its system log, and logging in every minute would flood it.
"""
from __future__ import annotations

import re
import threading
import time
from typing import Any

HOST_ARGV = ["cat", "/proc/stat", "/proc/meminfo", "/proc/loadavg", "/proc/net/dev"]
RETENTION_SECONDS = 48 * 3600
_LOADAVG = re.compile(r"^(\d+(?:\.\d+)?) \d+(?:\.\d+)? \d+(?:\.\d+)? \d+/\d+ \d+$")
_PHYSICAL = re.compile(r"^(eth|en|wl|bond)[\w.-]*$")


def _sum_traffic(interfaces: dict[str, tuple[int, int]]) -> tuple[int, int] | None:
    """Total traffic of the physical links; bonds replace their member ports."""
    names = [name for name in interfaces if _PHYSICAL.match(name)]
    bonds = [name for name in names if name.startswith("bond")]
    chosen = bonds or names
    if not chosen:
        return None
    return sum(interfaces[name][0] for name in chosen), sum(interfaces[name][1] for name in chosen)


def parse_proc(text: str) -> dict[str, Any]:
    """Raw counters from `cat /proc/stat /proc/meminfo /proc/loadavg /proc/net/dev`."""
    raw: dict[str, Any] = {"cpu_times": None, "mem_total": None, "mem_available": None, "load1": None, "traffic": None}
    interfaces: dict[str, tuple[int, int]] = {}
    for line in str(text or "").splitlines()[:4000]:
        stripped = line.strip()
        if stripped.startswith("cpu ") and raw["cpu_times"] is None:
            values = [int(value) for value in stripped.split()[1:9] if value.isdigit()]
            if len(values) >= 5:
                raw["cpu_times"] = (sum(values), values[3] + values[4])
        elif stripped.startswith("MemTotal:"):
            raw["mem_total"] = _kib(stripped)
        elif stripped.startswith("MemAvailable:"):
            raw["mem_available"] = _kib(stripped)
        elif _LOADAVG.match(stripped):
            raw["load1"] = float(stripped.split()[0])
        elif ":" in stripped and not stripped.startswith(("Inter-", "face")):
            name, _, rest = stripped.partition(":")
            fields = rest.split()
            if len(fields) >= 9 and all(field.isdigit() for field in (fields[0], fields[8])) and " " not in name:
                interfaces[name] = (int(fields[0]), int(fields[8]))
    raw["traffic"] = _sum_traffic(interfaces)
    return raw


def _kib(line: str) -> int | None:
    parts = line.split()
    return int(parts[1]) * 1024 if len(parts) >= 2 and parts[1].isdigit() else None


def parse_df(text: str) -> tuple[int, int] | None:
    """(total, used) bytes from `df -kP <path>`."""
    lines = [line.split() for line in str(text or "").splitlines() if line.strip()]
    for fields in lines[1:2]:
        if len(fields) >= 4 and fields[1].isdigit() and fields[2].isdigit():
            return int(fields[1]) * 1024, int(fields[2]) * 1024
    return None


def raw_from_agent(telemetry: dict[str, Any]) -> dict[str, Any]:
    """The same counters from an Agent heartbeat (CPU times need Agent 1.1.0)."""
    memory = telemetry.get("memory") if isinstance(telemetry.get("memory"), dict) else {}
    load = telemetry.get("load_average")
    times = telemetry.get("cpu_times")
    network = telemetry.get("network") if isinstance(telemetry.get("network"), dict) else {}
    interfaces = {}
    for name, value in network.items():
        if isinstance(value, dict) and isinstance(value.get("rx_bytes"), int) and isinstance(value.get("tx_bytes"), int):
            interfaces[str(name)] = (value["rx_bytes"], value["tx_bytes"])
    disks = [item for item in telemetry.get("disk") or [] if isinstance(item, dict)]
    disk = disks[0] if disks else {}
    return {
        "cpu_times": tuple(times) if isinstance(times, list) and len(times) == 2 and all(isinstance(x, int) for x in times) else None,
        "mem_total": memory.get("MemTotal") if isinstance(memory.get("MemTotal"), int) else None,
        "mem_available": memory.get("MemAvailable") if isinstance(memory.get("MemAvailable"), int) else None,
        "load1": float(load[0]) if isinstance(load, list) and load and isinstance(load[0], (int, float)) else None,
        "traffic": _sum_traffic(interfaces),
        "disk": (disk["total"], disk["used"]) if isinstance(disk.get("total"), int) and isinstance(disk.get("used"), int) else None,
    }


class HostSampler:
    """Turns raw counters into a sample, using the previous counters for rates."""

    def __init__(self):
        self._last: dict[str, tuple[float, dict[str, Any]]] = {}
        self._lock = threading.Lock()

    def sample(self, node_id: str, raw: dict[str, Any], at: float | None = None) -> dict[str, Any]:
        now = time.time() if at is None else at
        with self._lock:
            previous = self._last.get(node_id)
            self._last[node_id] = (now, raw)
        sample: dict[str, Any] = {"at": int(now), "cpu": None, "load1": raw.get("load1"), "mem_total": raw.get("mem_total"),
                                  "mem_used": None, "disk_total": None, "disk_used": None, "rx_rate": None, "tx_rate": None}
        if raw.get("mem_total") and raw.get("mem_available") is not None:
            sample["mem_used"] = max(0, raw["mem_total"] - raw["mem_available"])
        if raw.get("disk"):
            sample["disk_total"], sample["disk_used"] = raw["disk"]
        if previous:
            then, before = previous
            elapsed = now - then
            if raw.get("cpu_times") and before.get("cpu_times"):
                total = raw["cpu_times"][0] - before["cpu_times"][0]
                idle = raw["cpu_times"][1] - before["cpu_times"][1]
                if total > 0 and 0 <= idle <= total:
                    sample["cpu"] = round((total - idle) / total * 100, 1)
            if elapsed > 0 and raw.get("traffic") and before.get("traffic"):
                rx = raw["traffic"][0] - before["traffic"][0]
                tx = raw["traffic"][1] - before["traffic"][1]
                if rx >= 0 and tx >= 0:  # counters reset on reboot
                    sample["rx_rate"], sample["tx_rate"] = round(rx / elapsed, 1), round(tx / elapsed, 1)
        return sample


def summary(points: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The newest values, as percentages where that helps a card."""
    if not points:
        return None
    last = points[-1]

    def percent(used, total):
        return round(used / total * 100, 1) if used is not None and total else None

    # CPU and rates appear from the second sample on; use the newest that has them.
    newest = {key: next((point[key] for point in reversed(points) if point.get(key) is not None), None)
              for key in ("cpu", "rx_rate", "tx_rate")}
    return {"at": last["at"], "cpu": newest["cpu"], "load1": last.get("load1"),
            "mem_percent": percent(last.get("mem_used"), last.get("mem_total")), "mem_total": last.get("mem_total"),
            "disk_percent": percent(last.get("disk_used"), last.get("disk_total")), "disk_total": last.get("disk_total"),
            "rx_rate": newest["rx_rate"], "tx_rate": newest["tx_rate"]}
