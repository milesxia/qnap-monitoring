"""Mount inspection (read-only): what is mounted into the panel, and whether each
Compose project's files can be read and saved from it.

Compose records the host paths of a project's files on its containers. The panel
can only edit and rebuild a project when those exact paths exist inside the
panel too (mounted at the same path, read-write), so the check compares the two
and says which volume line is missing.
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

from app.services.docker_container_ops import is_management_container


def _own_container(engine: Any) -> dict[str, Any] | None:
    if engine is None or not getattr(engine, "enabled", False):
        return None
    host_id = os.environ.get("HOSTNAME", "").strip()
    candidates = [host_id] if host_id else []
    candidates.append(os.environ.get("QNAP_MANAGEMENT_CONTAINER_NAME", "qnap-monitoring"))
    for candidate in candidates:
        try:
            detail = engine.inspect_container(candidate)
        except Exception:
            continue
        if is_management_container(detail.get("id", ""), detail.get("name", "")):
            return detail
    return None


def _writable(path: Path) -> bool:
    try:
        flags = os.statvfs(path).f_flag
        return not bool(flags & getattr(os, "ST_RDONLY", 1)) and os.access(path, os.W_OK)
    except OSError:
        return False


def _panel_mounts(engine: Any) -> list[dict[str, Any]]:
    detail = _own_container(engine)
    mounts = []
    for mount in (detail or {}).get("mounts", []) or []:
        destination = str(mount.get("Destination") or "")
        if not destination:
            continue
        target = Path(destination)
        kind = "socket" if destination.endswith(".sock") else str(mount.get("Type") or "bind")
        mounts.append({
            "source": str(mount.get("Source") or mount.get("Name") or ""),
            "destination": destination,
            "type": kind,
            "read_write": bool(mount.get("RW", True)),
            "accessible": target.exists(),
        })
    return sorted(mounts, key=lambda item: item["destination"])


def _matching_mount(path: str, mounts: list[dict[str, Any]]) -> dict[str, Any] | None:
    best = None
    for mount in mounts:
        destination = mount["destination"].rstrip("/") or "/"
        if path == destination or path.startswith(destination + "/"):
            if best is None or len(destination) > len(best["destination"]):
                best = mount
    return best


def inspect(engine: Any, discovery: Any) -> dict[str, Any]:
    mounts = _panel_mounts(engine)
    result = discovery.discover(engine=engine, force=True) if discovery is not None else {"projects": []}
    projects = []
    for project in result.get("projects", []):
        directory = str(project.get("directory", ""))
        recorded: list[str] = []
        for container in project.get("containers", []) or []:
            for item in str(container.get("config_files") or "").split(","):
                item = item.strip()
                if item and item not in recorded:
                    recorded.append(item)
        files = recorded or [str(Path(directory) / entry["name"]) for entry in project.get("compose_files", []) if entry.get("name")]
        checks = []
        for path in files[:8]:
            exists = Path(path).is_file()
            checks.append({"path": path, "readable": exists and os.access(path, os.R_OK)})
        folder = Path(directory)
        readable = bool(checks) and all(item["readable"] for item in checks)
        writable = readable and _writable(folder)
        mount = _matching_mount(directory, mounts)
        if readable and writable:
            status = "ok"
        elif readable:
            status = "read_only"
        else:
            status = "not_mounted"
        parent = str(folder.parent)
        projects.append({
            "project_name": project.get("project_name", ""),
            "directory": directory,
            "status": status,
            "files": checks,
            "mount": {"source": mount["source"], "destination": mount["destination"], "read_write": mount["read_write"]} if mount else None,
            "fix": None if status == "ok" else f"- {parent}:{parent}",
        })
    projects.sort(key=lambda item: (item["status"] == "ok", item["project_name"].casefold()))
    return {
        "panel_container_found": bool(mounts),
        "mounts": mounts,
        "projects": projects,
        "summary": {
            "mounts": len(mounts),
            "accessible": sum(1 for item in mounts if item["accessible"]),
            "projects": len(projects),
            "problems": sum(1 for item in projects if item["status"] != "ok"),
        },
        "checked_at": int(time.time()),
    }
