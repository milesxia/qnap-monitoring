"""Temperatures, fans and disks from the NAS's own `getsysinfo`, for when SNMP is switched off.

The collectors read these over SNMP, which QTS ships disabled. The same figures come from the
`/sbin/getsysinfo` command that every QTS and QuTS hero system has. It is run in the host's file
system the way the fan and graphics card collectors already run `hal_app` and `nvidia-smi`, and
only its "get" functions are used.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
from typing import Callable

from app.metrics import MetricSample

COMMAND = "/sbin/getsysinfo"
TIMEOUT = 4.0
MAX_DISKS = 32
MAX_FANS = 16
SLOW_EVERY = 600  # models and capacities do not change; asking for them can wake a disk
UNITS = {"B": 1, "K": 1024, "M": 1024 ** 2, "G": 1024 ** 3, "T": 1024 ** 4}


def _root() -> str:
    return os.environ.get("QNAP_FAN_HOST_ROOT", "/host-proc/1/root")


def run(*arguments: str) -> str:
    root, chroot = _root(), shutil.which("chroot")
    if not chroot or not os.path.isfile(os.path.join(root, COMMAND.lstrip("/"))):
        return ""
    try:
        result = subprocess.run([chroot, root, COMMAND, *arguments], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                errors="replace", timeout=TIMEOUT, check=False, env={"PATH": "/sbin:/bin:/usr/sbin:/usr/bin"})
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout.strip()


def number(text: str) -> float | None:
    """The first number of "45 C/113 F" or "1054 RPM"; None for "--" and negative placeholders."""
    match = re.match(r"\s*(\d+(?:\.\d+)?)", text or "")
    return float(match.group(1)) if match else None


def capacity(text: str) -> float | None:
    match = re.match(r"\s*(\d+(?:\.\d+)?)\s*([KMGT]?)i?B?", text or "", re.I)
    return float(match.group(1)) * UNITS[match.group(2).upper() or "B"] if match else None


class NasSysinfo:
    def __init__(self, runner: Callable[..., str] = run, clock: Callable[[], float] = time.monotonic):
        self._run, self._clock = runner, clock
        self._lock = threading.Lock()
        self._disks: dict[int, dict] = {}
        self._disks_at = -SLOW_EVERY
        self._missing_until = 0.0

    def read(self, temperatures: bool, fans: bool, disks: bool, inventory: bool) -> list[MetricSample]:
        """Only what the other collectors did not deliver."""
        if not (temperatures or fans or disks or inventory) or self._clock() < self._missing_until:
            return []
        with self._lock:
            count = number(self._run("hdnum"))
            system = number(self._run("systmp")) if temperatures else None
            if count is None and number(self._run("sysfannum")) is None:
                self._missing_until = self._clock() + SLOW_EVERY  # not a QNAP system, or no access to it
                return []
            samples: list[MetricSample] = []

            def add(name: str, value: float | None, **labels: str) -> None:
                if value is not None:
                    samples.append(MetricSample(name, {**labels, "source": "getsysinfo"}, value))

            if temperatures:
                add("qnap_system_cpu_temperature_celsius", number(self._run("cputmp")))
                add("qnap_system_system_temperature_celsius", system)
            if fans:
                for index in range(1, min(MAX_FANS, int(number(self._run("sysfannum")) or 0)) + 1):
                    add("qnap_fan_speed_rpm", number(self._run("sysfan", str(index))), fan_uid=f"sysinfo-system-{index}",
                        fan_name=f"系统风扇 {index}", fan_type="system", channel=str(index))
            if disks or inventory:
                self._read_disks(int(count or 0))
                for index, disk in self._disks.items():
                    labels = {"disk_id": str(index), "disk_model": disk["model"]}
                    if disks:
                        add("qnap_disk_temperature_celsius", number(self._run("hdtmp", str(index))) or None, **labels)
                    if inventory:
                        add("qnap_disk_inventory_capacity_bytes", disk["capacity"] or 0.0, status=disk["status"], **labels)
            return samples

    def _read_disks(self, count: int) -> None:
        if self._clock() - self._disks_at < SLOW_EVERY:
            return
        found = {}
        for index in range(1, min(MAX_DISKS, count) + 1):
            status = self._run("hdstatus", str(index))
            if status.strip().startswith("-5"):
                continue  # an empty bay
            model = re.sub(r"\s+", " ", self._run("hdmodel", str(index))).strip(" -")
            size = capacity(self._run("hdcapacity", str(index)))
            if not model and not size:
                continue
            smart = self._run("hdsmart", str(index)).strip()
            found[index] = {"model": model, "capacity": size, "status": smart if smart and smart != "--" else status}
        self._disks, self._disks_at = found, self._clock()
