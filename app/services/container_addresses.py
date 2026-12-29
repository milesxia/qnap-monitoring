"""Where a container of this NAS can be reached: published ports, ports it really listens on when it shares the
host's network, its own address on a bridged or QNAP virtual-switch network, and Docker's gateway."""
from __future__ import annotations

import ipaddress
import os
import re
import time
from pathlib import Path
from typing import Any

_KEPT: dict[str, tuple[float, dict[str, Any]]] = {}
KEEP_SECONDS = 120


def _proc_root() -> Path:
    return Path(os.environ.get("QNAP_HOST_PROC_ROOT", "/host-proc"))


def _listening(table: Path) -> dict[str, int]:
    """inode -> port of every TCP socket waiting for connections that others can reach."""
    found = {}
    try:
        lines = table.read_text().splitlines()[1:]
    except OSError:
        return found
    for line in lines:
        fields = line.split()
        if len(fields) < 10 or fields[3] != "0A":
            continue
        address, _, port = fields[1].partition(":")
        if address in {"0100007F", "00000000000000000000000001000000"}:
            continue
        found[fields[9]] = int(port, 16)
    return found


def listening_ports(container_id: str, pid: int, shares_host: bool) -> list[int]:
    """The ports the processes of a container listen on, from the host's /proc (mounted read-only)."""
    root = _proc_root()
    if pid <= 0 or not (root / str(pid)).exists():
        return []
    sockets: dict[str, int] = {}
    for table in ("tcp", "tcp6"):
        sockets.update(_listening(root / str(pid) / "net" / table))
    if not shares_host:
        return sorted(set(sockets.values()))
    # On the host's network the table lists the whole NAS: keep the sockets this container holds.
    members = [str(pid)]
    try:
        for entry in root.iterdir():
            if entry.name.isdigit() and entry.name != str(pid):
                try:
                    if container_id in (entry / "cgroup").read_text():
                        members.append(entry.name)
                except OSError:
                    continue
    except OSError:
        pass
    ports = set()
    for member in members[:200]:
        try:
            for handle in (root / member / "fd").iterdir():
                try:
                    match = re.fullmatch(r"socket:\[(\d+)\]", os.readlink(handle))
                except OSError:
                    continue
                if match and match.group(1) in sockets:
                    ports.add(sockets[match.group(1)])
        except OSError:
            continue
    return sorted(ports)


def gateway(table: Path = Path("/proc/net/route")) -> str:
    """The NAS as seen from the panel's own container."""
    try:
        for line in table.read_text().splitlines()[1:]:
            fields = line.split()
            if len(fields) > 3 and fields[1] == "00000000" and int(fields[3], 16) & 2:
                return str(ipaddress.IPv4Address(int(fields[2], 16).to_bytes(4, "little")))
    except (OSError, ValueError):
        pass
    return ""


def reach_of(engine: Any, container: dict[str, Any]) -> dict[str, Any]:
    """{"host": on the host's network, "ports": listening or declared private ports, "addresses": own IPs}"""
    key = str(container.get("id") or "")
    kept = _KEPT.get(key)
    if kept and time.monotonic() - kept[0] < KEEP_SECONDS:
        return kept[1]
    result: dict[str, Any] = {"host": False, "ports": [], "addresses": []}
    try:
        item = engine.inspect_container_raw(key)
    except Exception:
        return result
    host = item.get("HostConfig") if isinstance(item.get("HostConfig"), dict) else {}
    config = item.get("Config") if isinstance(item.get("Config"), dict) else {}
    state = item.get("State") if isinstance(item.get("State"), dict) else {}
    networks = ((item.get("NetworkSettings") or {}).get("Networks") or {}) if isinstance(item.get("NetworkSettings"), dict) else {}
    result["host"] = host.get("NetworkMode") == "host"
    declared = [int(name.partition("/")[0]) for name in config.get("ExposedPorts") or {} if name.endswith("/tcp") and name.partition("/")[0].isdigit()]
    listening = listening_ports(str(item.get("Id") or key), int(state.get("Pid") or 0), result["host"])
    # What it listens on is the truth; what the image declares is the next best thing.
    result["ports"] = listening or sorted(declared)
    for network in networks.values():
        address = str((network or {}).get("IPAddress") or "") if isinstance(network, dict) else ""
        try:
            if address and ipaddress.ip_address(address).is_private:
                result["addresses"].append(address)
        except ValueError:
            continue
    if len(_KEPT) > 300:
        _KEPT.clear()
    _KEPT[key] = (time.monotonic(), result)
    return result
