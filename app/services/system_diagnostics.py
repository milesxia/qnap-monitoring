"""Read-only checks that explain missing hardware data. Nothing here changes QTS."""
from __future__ import annotations

import os
import stat
import time
from pathlib import Path

from app.services import host_network
from app.services.snmp_probe import probe

# Host paths the one-click compose file mounts read-only for the V10 collectors.
HOST_MOUNTS = (
    ("host_proc", "/host-proc"),
    ("host_sys", "/host-sys"),
    ("host_config", "/host-etc-config"),
    ("share", "/share"),
)


def _mounted(path: str) -> bool:
    folder = Path(path)
    try:
        return folder.is_dir() and next(folder.iterdir(), None) is not None
    except OSError:
        return False


def _privileged() -> bool:
    """A privileged container holds (nearly) every capability in its effective set."""
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("CapEff:"):
                return bin(int(line.split()[1], 16)).count("1") >= 38
    except (OSError, ValueError, IndexError):
        pass
    return False


def _docker_socket() -> dict:
    path = os.environ.get("QNAP_DOCKER_SOCKET_PATH", "/var/run/docker.sock")
    try:
        ok = stat.S_ISSOCK(os.stat(path).st_mode)
    except OSError:
        ok = False
    return {"path": path, "ok": ok}


def collect() -> dict:
    nas_ip = os.environ.get("NAS_IP", "").strip()
    snmp = probe(nas_ip, os.environ.get("SNMP_COMMUNITY", "public")) if nas_ip else {"ok": False, "code": "not_configured"}
    return {
        "snmp": {"host": nas_ip, **snmp},
        "mounts": [{"key": key, "path": path, "ok": _mounted(path)} for key, path in HOST_MOUNTS],
        "privileged": _privileged(),
        "host_network": host_network.state(),
        "docker_socket": _docker_socket(),
        "checked_at": int(time.time()),
    }
