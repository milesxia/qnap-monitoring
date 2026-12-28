"""The main CPU and memory figures, counted the way the NAS's own system pages count them.

Linux keeps one set of raw numbers, but "memory in use" and "CPU busy" can be counted in several
ways, and QTS does not publish which it uses. So the panel keeps every way side by side and:

* follows the user's choice when there is one;
* otherwise, when the NAS answers SNMP, compares every way with the CPU and memory figures that
  QTS itself reports there and settles on the closest;
* otherwise uses the usual QNAP way: cache does not count as memory in use, waiting for a disk
  does not count as CPU work.
"""
from __future__ import annotations

import glob
import json
import os
import re
import threading
import time
from collections import deque
from typing import Any, Callable

from app.metrics import MetricSample
from app.services.snmp_probe import get_values

SETTING_KEY = "host_figures"
AUTO = "auto"
MEMORY_WAYS = ("cache", "cache_slab", "kernel", "all")
CPU_WAYS = ("busy", "busy_iowait")
REPORTED = "reported"
DEFAULTS = {"memory": "cache", "cpu": "busy"}

# QNAP NAS-MIB, systemInfo: systemCPU-Usage, systemTotalMem, systemFreeMem, e.g. "5.70 %" and "7854.7 MB".
# The newer systemInfoEx free memory (…24681.1.3.3) is not used: it leaves the cache out of "free".
OID_CPU = "1.3.6.1.4.1.24681.1.2.1.0"
OID_TOTAL = "1.3.6.1.4.1.24681.1.2.2.0"
OID_FREE = "1.3.6.1.4.1.24681.1.2.3.0"
READ_EVERY = 10
RETRY_EVERY = 300
MISSES_ALLOWED = 3
FRESH_SECONDS = 45

MEMORY_CLOSE = 1.5      # points; closer than this counts as the same way of counting
MEMORY_READINGS = 3
CPU_READINGS = 30       # single CPU readings jump by tens of points, so only averages can be compared
CPU_APART = 2.0


def _number(value: Any) -> float | None:
    match = re.search(r"-?\d+(?:\.\d+)?", str(value if value is not None else ""))
    return float(match.group()) if match else None


def _bytes(value: Any) -> float | None:
    number = _number(value)
    if number is None:
        return None
    unit = re.search(r"([KMGT])i?B?\s*$", str(value).strip(), re.I)
    return number * 1024 ** " KMGT".index((unit.group(1).upper() if unit else "M"))


def parse_reported(values: dict[str, Any]) -> dict | None:
    cpu, total, free = _number(values.get(OID_CPU)), _bytes(values.get(OID_TOTAL)), _bytes(values.get(OID_FREE))
    if cpu is not None and not 0 <= cpu <= 100:
        cpu = None
    memory = None
    if total and free is not None and 0 <= free <= total:
        memory = {"total": total, "used": total - free, "percent": (total - free) * 100 / total}
    return {"cpu": cpu, "memory": memory} if cpu is not None or memory else None


def read_memory(proc_root: str | None = None) -> dict | None:
    """Raw memory numbers in bytes, or None where the host's /proc is not mounted."""
    root = proc_root or os.environ.get("QNAP_HOST_PROC_ROOT", "/host-proc")
    raw: dict[str, int] = {}
    try:
        with open(os.path.join(root, "meminfo"), encoding="utf-8", errors="replace") as handle:
            for line in handle:
                name, _, rest = line.partition(":")
                number = rest.split()
                if number and number[0].isdigit():
                    raw[name] = int(number[0]) * 1024
    except OSError:
        return None
    if not raw.get("MemTotal"):
        return None
    arc_size = arc_evictable = 0
    # QuTS hero keeps the ZFS cache statistics under /proc/lpl, OpenZFS under /proc/spl.
    for path in [os.path.join(root, "lpl/kstat/zfs/arcstats"), *sorted(glob.glob(os.path.join(root, "*/kstat/zfs/arcstats")))]:
        try:
            with open(path, encoding="utf-8", errors="replace") as handle:
                rows = {parts[0]: parts[2] for parts in map(str.split, handle) if len(parts) >= 3}
        except OSError:
            continue
        arc_size, arc_evictable = (int(rows[key]) if rows.get(key, "").isdigit() else 0 for key in ("size", "evictable"))
        break
    return {"total": raw["MemTotal"], "free": raw.get("MemFree", 0), "buffers": raw.get("Buffers", 0),
            "cached": raw.get("Cached", 0), "slab": raw.get("SReclaimable", 0),
            "available": raw.get("MemAvailable"), "arc_size": arc_size, "arc_evictable": arc_evictable}


def memory_ways(raw: dict) -> dict[str, float]:
    """Bytes in use for every way of counting."""
    total = raw["total"]
    # QuTS hero: the part of the ZFS cache that can be given back counts as free, the rest as used.
    cache = total - raw["free"] - raw["buffers"] - raw["cached"] - raw["arc_evictable"]
    ways = {"cache": cache, "cache_slab": cache - raw["slab"], "all": total - raw["free"]}
    if raw.get("available"):
        ways["kernel"] = total - raw["available"]
    return {key: float(min(total, max(0, value))) for key, value in ways.items()}


class HostFigures:
    def __init__(self, load: Callable[[], str] | None = None, save: Callable[[str], None] | None = None,
                 reader: Callable[[], dict | None] | None = None, clock: Callable[[], float] = time.time):
        self._load, self._save, self._reader, self._clock = load, save, reader or self._read_snmp, clock
        self._lock = threading.Lock()
        self._memory_gaps: deque[dict[str, float]] = deque(maxlen=30)
        self._cpu_pairs: deque[tuple[float, float, float]] = deque(maxlen=180)
        self._cpu_reported: deque[tuple[float, float]] = deque(maxlen=60)
        self.raw_memory: dict | None = None
        self.reported: dict | None = None
        self.reported_at = 0.0
        self.misses = MISSES_ALLOWED  # until the first answer, ask only now and then
        stored: dict = {}
        try:
            stored = json.loads(load() or "{}") if load else {}
        except (ValueError, TypeError):
            pass
        stored = stored if isinstance(stored, dict) else {}
        self.choice = {"memory": self._valid("memory", stored.get("memory")), "cpu": self._valid("cpu", stored.get("cpu"))}
        learned = stored.get("learned") if isinstance(stored.get("learned"), dict) else {}
        self.learned = {kind: value for kind in DEFAULTS
                        if (value := self._valid(kind, learned.get(kind))) != AUTO}

    @staticmethod
    def _valid(kind: str, value: Any) -> str:
        allowed = (*MEMORY_WAYS, REPORTED) if kind == "memory" else CPU_WAYS
        return value if value in allowed else AUTO

    def _store(self) -> None:
        if self._save:
            self._save(json.dumps({**self.choice, "learned": self.learned}))

    # ------------------------------------------------------ which way applies
    def way(self, kind: str) -> str:
        chosen = self.choice[kind] if self.choice[kind] != AUTO else self.learned.get(kind, DEFAULTS[kind])
        if chosen == REPORTED and not self._fresh_memory():
            return DEFAULTS[kind]  # the NAS stopped answering; count it ourselves until it is back
        return chosen

    def _fresh(self) -> dict | None:
        return self.reported if self.reported and self._clock() - self.reported_at <= FRESH_SECONDS else None

    def _fresh_memory(self) -> dict | None:
        return (self._fresh() or {}).get("memory")

    def choose(self, memory: str | None = None, cpu: str | None = None) -> None:
        for kind, value in (("memory", memory), ("cpu", cpu)):
            if value is None:
                continue
            if value != AUTO and self._valid(kind, value) != value:
                raise ValueError(kind)
        with self._lock:
            if memory is not None:
                self.choice["memory"] = memory
            if cpu is not None:
                self.choice["cpu"] = cpu
            self._store()

    # ------------------------------------------------- figures for the panel
    def memory(self) -> dict | None:
        """Memory in use right now; None where the host's /proc cannot be read directly."""
        raw = read_memory()
        self.raw_memory = raw
        if raw is None:
            return None
        way, reported = self.way("memory"), self._fresh_memory()
        if way == REPORTED and reported:
            used = reported["percent"] / 100 * raw["total"]
        else:
            ways = memory_ways(raw)
            used = ways.get(way, ways["cache"])
        return {"total": float(raw["total"]), "used": used, "available": raw["total"] - used,
                "used_percent": used * 100 / raw["total"], "free": float(raw["free"]),
                "cached": float(raw["cached"]), "buffered": float(raw["buffers"])}

    def apply(self, samples: list[MetricSample]) -> list[MetricSample]:
        """The collector's samples with CPU and memory counted the chosen way, so that the pages,
        saved history and alerts all show the same figures."""
        memory = self.memory() if any(item.name == "qnap_host_memory_used_percent" for item in samples) else None
        with_wait = {tuple(sorted(item.labels.items())): item.value for item in samples
                     if item.name == "qnap_host_cpu_usage_including_iowait_percent"} if self.way("cpu") == "busy_iowait" else {}
        result = []
        for item in samples:
            value = None
            if memory and item.name.startswith("qnap_host_memory_"):
                value = memory.get(item.name.removeprefix("qnap_host_memory_"))
            elif with_wait and item.name == "qnap_host_cpu_usage_percent":
                value = with_wait.get(tuple(sorted(item.labels.items())))
            result.append(item if value is None else MetricSample(item.name, dict(item.labels), value))
        return result

    # ----------------------------------------------- learning from QTS itself
    @staticmethod
    def _read_snmp() -> dict | None:
        host, community = os.environ.get("NAS_IP", "").strip(), os.environ.get("SNMP_COMMUNITY", "public")
        return parse_reported(get_values(host, community, (OID_CPU, OID_TOTAL, OID_FREE))) if host else None

    def next_read(self) -> float:
        return READ_EVERY if self.misses < MISSES_ALLOWED else RETRY_EVERY

    def observe(self, busy: float | None, busy_iowait: float | None) -> bool:
        """Ask QTS for its own figures and compare. The CPU arguments are the panel's readings of now."""
        reported = self._reader()
        if reported is None:
            self.misses += 1
            return False
        self.misses = 0
        now = self._clock()
        raw = read_memory() or self.raw_memory
        with self._lock:
            before = dict(self.learned)
            memory = reported.get("memory")
            if memory and raw and abs(memory["total"] - raw["total"]) > raw["total"] * 0.05:
                return False  # NAS_IP points at another machine
            self.reported, self.reported_at = reported, now
            if memory and raw:
                self._memory_gaps.append({key: abs(used * 100 / raw["total"] - memory["percent"])
                                          for key, used in memory_ways(raw).items()})
                self._learn_memory()
            if reported.get("cpu") is not None:
                self._cpu_reported.append((now, reported["cpu"]))
                if busy is not None and busy_iowait is not None:
                    self._cpu_pairs.append((reported["cpu"], busy, busy_iowait))
                    self._learn_cpu()
            if self.learned != before:
                self._store()
        return True

    def _learn_memory(self) -> None:
        if len(self._memory_gaps) < MEMORY_READINGS:
            return
        gaps = {key: sum(row.get(key, 100.0) for row in self._memory_gaps) / len(self._memory_gaps) for key in MEMORY_WAYS}
        best = min(gaps, key=gaps.get)
        current = self.learned.get("memory", DEFAULTS["memory"])
        if gaps[best] > MEMORY_CLOSE:
            # QTS counts in a way of its own: show the figure it reports.
            self.learned["memory"] = REPORTED
        elif current == REPORTED or gaps[best] < gaps[current] - 0.3:
            self.learned["memory"] = best
        else:
            self.learned["memory"] = current

    def _learn_cpu(self) -> None:
        if len(self._cpu_pairs) < CPU_READINGS or len({row[0] for row in self._cpu_pairs}) < 3:
            return
        reported, busy, wait = (sum(column) / len(self._cpu_pairs) for column in zip(*self._cpu_pairs))
        # Only a machine that really waits for its disks shows which way QTS counts.
        if wait - busy < CPU_APART or abs(abs(reported - busy) - abs(reported - wait)) < CPU_APART / 2:
            return
        self.learned["cpu"] = "busy" if abs(reported - busy) < abs(reported - wait) else "busy_iowait"

    # ----------------------------------------------------- the comparison page
    def describe(self, recent: list[dict]) -> dict:
        """Every way of counting next to QTS's own figures, for the monitor page."""
        now = self._clock()
        raw = read_memory() or self.raw_memory
        reported = self._fresh() or {}
        minute = [row for row in recent if row["ts"] > now - 62]

        def average(values: list) -> float | None:
            values = [value for value in values if value is not None]
            return round(sum(values) / len(values), 1) if values else None

        ways = memory_ways(raw) if raw else {}
        memory_rows = [{"key": key, "used_bytes": ways[key], "percent": round(ways[key] * 100 / raw["total"], 1)}
                       for key in MEMORY_WAYS if key in ways]
        memory = reported.get("memory")
        qts_minute = [value for at, value in self._cpu_reported if at > now - 62]
        return {
            "source": "snmp" if reported else "",
            "memory": {
                "choice": self.choice["memory"], "active": self.way("memory"), "rows": memory_rows,
                "total_bytes": raw["total"] if raw else None, "learned": "memory" in self.learned,
                "parts": {key: raw[key] for key in ("free", "buffers", "cached", "slab", "arc_size", "arc_evictable")} if raw else None,
                "reported": {"percent": round(memory["percent"], 1), "used_bytes": memory["used"]} if memory else None,
            },
            "cpu": {
                "choice": self.choice["cpu"], "active": self.way("cpu"), "learned": "cpu" in self.learned,
                "rows": [{"key": key, "now": next((row[field] for row in reversed(minute) if row.get(field) is not None), None),
                          "average": average([row.get(field) for row in minute])}
                         for key, field in (("busy", "cpu_busy"), ("busy_iowait", "cpu_wait"))],
                "reported": {"now": reported["cpu"], "average": average(qts_minute)} if reported.get("cpu") is not None else None,
            },
        }
