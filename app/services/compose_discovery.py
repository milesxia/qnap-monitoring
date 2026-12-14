from __future__ import annotations

import hashlib
import os
import stat
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


# Your own projects, and Container Station's applications (it keeps each one in
# <application>/<name>/docker-compose.yml plus docker-compose.resource.yml).
CONTAINER_STATION_APPLICATIONS = "/share/CACHEDEV1_DATA/.qpkg/container-station/data/application"
DEFAULT_COMPOSE_ROOTS = os.pathsep.join(("/share/Container", CONTAINER_STATION_APPLICATIONS))

COMPOSE_FILENAMES = (
    "compose.yaml",
    "compose.yml",
    "docker-compose.yaml",
    "docker-compose.yml",
)
SKIP_DIRECTORY_NAMES = {
    ".git",
    ".snapshot",
    "@Recycle",
    "@Recently-Snapshot",
    "lost+found",
    "node_modules",
    "vendor",
    "__pycache__",
}
MAX_CONTAINERS = 200
MAX_PROJECT_CONTAINERS = 100


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe_text(value: Any, limit: int = 256) -> str:
    if not isinstance(value, (str, int, float, bool)):
        return ""
    return str(value).replace("\x00", "")[:limit]


def _is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


class ComposeProjectDiscovery:
    """Read-only Compose project discovery within explicitly allowed QNAP roots.

    The default root follows the project's QNAP deployment convention:
    /share/Container/<project-name>. Only Compose filenames and file metadata
    are read. YAML and .env contents are never opened or returned.
    """

    def __init__(
        self,
        roots: list[str] | tuple[str, ...] | None = None,
        share_base: str | Path = "/share",
        cache_seconds: float = 30.0,
        max_depth: int = 2,
        max_directories: int = 1000,
        max_projects: int = 300,
    ) -> None:
        if roots is None:
            raw = os.environ.get("QNAP_COMPOSE_ROOTS", DEFAULT_COMPOSE_ROOTS)
            roots = [item.strip() for item in raw.split(os.pathsep) if item.strip()]
        self._configured_roots = tuple(str(item) for item in roots)
        self._share_base = Path(share_base)
        self._cache_seconds = max(0.0, min(float(cache_seconds), 300.0))
        self._max_depth = max(0, min(int(max_depth), 4))
        self._max_directories = max(1, min(int(max_directories), 5000))
        self._max_projects = max(1, min(int(max_projects), 1000))
        self._lock = threading.Lock()
        self._cache_at = 0.0
        self._cache: dict[str, Any] | None = None

    @classmethod
    def from_environment(cls) -> "ComposeProjectDiscovery":
        def bounded_int(name: str, default: int, minimum: int, maximum: int) -> int:
            try:
                value = int(os.environ.get(name, str(default)))
            except (TypeError, ValueError):
                value = default
            return max(minimum, min(value, maximum))

        try:
            cache_seconds = float(os.environ.get("QNAP_COMPOSE_CACHE_SECONDS", "30"))
        except (TypeError, ValueError):
            cache_seconds = 30.0
        return cls(
            cache_seconds=cache_seconds,
            max_depth=bounded_int("QNAP_COMPOSE_SCAN_MAX_DEPTH", 2, 0, 4),
            max_directories=bounded_int("QNAP_COMPOSE_SCAN_MAX_DIRECTORIES", 1000, 1, 5000),
            max_projects=bounded_int("QNAP_COMPOSE_SCAN_MAX_PROJECTS", 300, 1, 1000),
        )

    def _resolve_roots(self) -> tuple[list[Path], list[dict[str, str]]]:
        roots: list[Path] = []
        warnings: list[dict[str, str]] = []
        try:
            share = self._share_base.resolve(strict=True)
        except OSError:
            return [], [{"code": "share_mount_unavailable", "path": str(self._share_base)}]
        if not share.is_dir():
            return [], [{"code": "share_mount_unavailable", "path": str(share)}]

        seen: set[str] = set()
        for raw in self._configured_roots:
            candidate = Path(raw)
            if not candidate.is_absolute() or ".." in candidate.parts:
                warnings.append({"code": "invalid_compose_root", "path": raw[:512]})
                continue
            try:
                resolved = candidate.resolve(strict=True)
            except OSError:
                warnings.append({"code": "compose_root_unavailable", "path": raw[:512]})
                continue
            if not resolved.is_dir() or not _is_relative_to(resolved, share):
                warnings.append({"code": "compose_root_outside_share", "path": raw[:512]})
                continue
            key = str(resolved)
            if key in seen:
                continue
            seen.add(key)
            roots.append(resolved)
        return roots, warnings

    @staticmethod
    def _compose_file_metadata(directory: Path) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        for filename in COMPOSE_FILENAMES:
            path = directory / filename
            try:
                file_stat = path.stat(follow_symlinks=False)
                if not stat.S_ISREG(file_stat.st_mode):
                    continue
            except OSError:
                continue
            found.append({
                "name": filename,
                "size_bytes": max(0, int(file_stat.st_size)),
                "modified_at": datetime.fromtimestamp(file_stat.st_mtime, timezone.utc).isoformat(timespec="seconds"),
            })
        return found

    @staticmethod
    def _env_metadata(directory: Path) -> dict[str, Any] | None:
        path = directory / ".env"
        try:
            file_stat = path.stat(follow_symlinks=False)
            if not stat.S_ISREG(file_stat.st_mode):
                return None
        except OSError:
            return None
        return {
            "present": True,
            "size_bytes": max(0, int(file_stat.st_size)),
            "modified_at": datetime.fromtimestamp(file_stat.st_mtime, timezone.utc).isoformat(timespec="seconds"),
            "content_exposed": False,
        }

    def _scan_filesystem(self, roots: list[Path]) -> tuple[list[dict[str, Any]], int, bool, list[dict[str, str]]]:
        projects: list[dict[str, Any]] = []
        directories_seen = 0
        truncated = False
        warnings: list[dict[str, str]] = []

        def visit(directory: Path, root: Path, depth: int) -> None:
            nonlocal directories_seen, truncated
            if truncated:
                return
            if directories_seen >= self._max_directories or len(projects) >= self._max_projects:
                truncated = True
                return
            directories_seen += 1
            files = self._compose_file_metadata(directory)
            if files:
                try:
                    canonical = directory.resolve(strict=True)
                except OSError:
                    warnings.append({"code": "project_directory_unavailable", "path": str(directory)[:512]})
                    return
                if not _is_relative_to(canonical, root):
                    warnings.append({"code": "project_path_escape", "path": str(directory)[:512]})
                    return
                relative = canonical.relative_to(root)
                stable_id = hashlib.sha256(str(canonical).encode("utf-8")).hexdigest()[:20]
                projects.append({
                    "project_id": stable_id,
                    "project_name": canonical.name or root.name,
                    "directory": str(canonical),
                    "relative_directory": str(relative) if str(relative) != "." else ".",
                    "compose_files": files,
                    "env_file": self._env_metadata(canonical),
                    "containers": [],
                    "services": [],
                    "container_count": 0,
                    "running_count": 0,
                    "status": "not_deployed",
                    "discovery_source": "filesystem",
                })
                # A directory containing a Compose file is one project root.
                # Do not descend into its data/config subdirectories.
                return
            if depth >= self._max_depth:
                return
            try:
                entries = sorted(os.scandir(directory), key=lambda item: item.name.casefold())
            except OSError:
                warnings.append({"code": "directory_scan_failed", "path": str(directory)[:512]})
                return
            for entry in entries:
                if entry.name.startswith(".") or entry.name in SKIP_DIRECTORY_NAMES:
                    continue
                try:
                    if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                child = Path(entry.path)
                # Never follow symlinks and never leave the configured root.
                try:
                    canonical_child = child.resolve(strict=True)
                except OSError:
                    continue
                if not _is_relative_to(canonical_child, root):
                    warnings.append({"code": "directory_path_escape", "path": str(child)[:512]})
                    continue
                visit(canonical_child, root, depth + 1)
                if truncated:
                    break

        for root in roots:
            visit(root, root, 0)
            if truncated:
                break
        return projects, directories_seen, truncated, warnings

    @staticmethod
    def _container_inventory(engine: Any) -> tuple[list[dict[str, Any]], str, bool, list[dict[str, str]]]:
        if engine is None or not callable(getattr(engine, "list_containers", None)):
            return [], "unavailable", False, [{"code": "docker_engine_unavailable"}]
        try:
            result = engine.list_containers(MAX_CONTAINERS)
        except Exception:
            return [], "unavailable", False, [{"code": "docker_engine_unavailable"}]
        if not isinstance(result, dict) or not isinstance(result.get("items"), list):
            return [], "invalid", False, [{"code": "docker_container_inventory_invalid"}]
        items = result["items"]
        truncated = bool(result.get("truncated", False))
        inventory: list[dict[str, Any]] = []
        for item in items[:MAX_CONTAINERS]:
            if not isinstance(item, dict):
                continue
            labels = item.get("labels") if isinstance(item.get("labels"), dict) else {}
            project = _safe_text(labels.get("com.docker.compose.project"), 128)
            service = _safe_text(labels.get("com.docker.compose.service"), 128)
            working_dir = _safe_text(labels.get("com.docker.compose.project.working_dir"), 512)
            config_files = _safe_text(labels.get("com.docker.compose.project.config_files"), 1024)
            if not project:
                continue
            names = item.get("names") if isinstance(item.get("names"), list) else []
            inventory.append({
                "project_name": project,
                "service_name": service,
                "working_dir": working_dir,
                "config_files": config_files,
                "id": _safe_text(item.get("id"), 64),
                "name": _safe_text(names[0] if names else "", 160),
                "image": _safe_text(item.get("image"), 256),
                "state": _safe_text(item.get("state"), 40) or "unknown",
                "status": _safe_text(item.get("status"), 160),
            })
        return inventory, "complete" if not truncated else "truncated", truncated, []

    @staticmethod
    def _attach_containers(projects: list[dict[str, Any]], containers: list[dict[str, Any]], inventory_state: str) -> None:
        for project in projects:
            project_path = os.path.normpath(project["directory"])
            name = project["project_name"]
            matched = []
            for container in containers:
                working_dir = container.get("working_dir", "")
                config_files = container.get("config_files", "")
                matched_path = ""
                if working_dir:
                    try:
                        matched_path = os.path.normpath(str(Path(working_dir).resolve(strict=False)))
                    except (OSError, RuntimeError):
                        matched_path = os.path.normpath(working_dir)
                elif config_files:
                    first_config = config_files.split(",", 1)[0].strip()
                    try:
                        matched_path = os.path.normpath(str(Path(first_config).resolve(strict=False).parent))
                    except (OSError, RuntimeError):
                        matched_path = os.path.normpath(str(Path(first_config).parent))
                if matched_path and matched_path == project_path:
                    matched.append(container)
                elif not matched_path and container.get("project_name") == name:
                    matched.append(container)
            if matched:
                project["project_name"] = matched[0].get("project_name") or name
            project["containers"] = matched[:MAX_PROJECT_CONTAINERS]
            project["container_count"] = len(matched)
            project["running_count"] = sum(1 for item in matched if item.get("state") == "running")
            project["services"] = sorted({item["service_name"] for item in matched if item.get("service_name")})
            if inventory_state in {"unavailable", "invalid", "truncated"}:
                project["status"] = "unknown"
            elif not matched:
                project["status"] = "not_deployed"
            elif project["running_count"] == len(matched):
                project["status"] = "running"
            elif project["running_count"] > 0:
                project["status"] = "partial"
            else:
                project["status"] = "stopped"
            project["discovery_source"] = "filesystem+docker-labels"
            project["files_reachable"] = True

    @staticmethod
    def _label_only_projects(projects: list[dict[str, Any]], containers: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Projects Docker knows about whose folder is not mounted into the panel.

        They are listed (status, containers) so nothing silently disappears, with
        the exact volume line that makes their files editable: the parent folder,
        mounted at the same path, read-write.
        """
        claimed = {item.get("id") for project in projects for item in project.get("containers", [])}
        groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for container in containers:
            if container.get("id") in claimed:
                continue
            directory = container.get("working_dir", "")
            if not directory and container.get("config_files"):
                directory = str(Path(container["config_files"].split(",", 1)[0].strip()).parent)
            if not directory or not directory.startswith("/"):
                continue
            groups.setdefault((container.get("project_name", ""), os.path.normpath(directory)), []).append(container)
        found = []
        for (name, directory), items in sorted(groups.items()):
            files = []
            for item in (items[0].get("config_files") or "").split(","):
                if item.strip() and Path(item.strip()).name not in files:
                    files.append(Path(item.strip()).name)
            running = sum(1 for item in items if item.get("state") == "running")
            parent = str(Path(directory).parent)
            found.append({
                "project_id": hashlib.sha256(("labels:" + directory).encode("utf-8")).hexdigest()[:20],
                "project_name": name or Path(directory).name,
                "directory": directory,
                "relative_directory": "",
                "compose_files": [],
                "env_file": None,
                "containers": items[:MAX_PROJECT_CONTAINERS],
                "services": sorted({item["service_name"] for item in items if item.get("service_name")}),
                "container_count": len(items),
                "running_count": running,
                "status": "running" if running == len(items) else ("partial" if running else "stopped"),
                "discovery_source": "docker-labels",
                "files_reachable": False,
                "recorded_files": files[:8],
                "mount_hint": f"- {parent}:{parent}",
            })
        return found

    def discover(self, engine: Any = None, force: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            if not force and self._cache is not None and now - self._cache_at < self._cache_seconds:
                return dict(self._cache)
            roots, root_warnings = self._resolve_roots()
            projects, directories_seen, truncated, scan_warnings = self._scan_filesystem(roots)
            containers, inventory_state, inventory_truncated, inventory_warnings = self._container_inventory(engine)
            self._attach_containers(projects, containers, inventory_state)
            if inventory_state == "complete":
                projects.extend(self._label_only_projects(projects, containers))
            projects.sort(key=lambda item: (item["project_name"].casefold(), item["directory"].casefold()))
            result = {
                "configured": bool(self._configured_roots),
                "roots": [str(root) for root in roots],
                "projects": projects,
                "scan": {
                    "scanned_at": _utc_now(),
                    "directories_scanned": directories_seen,
                    "projects_found": len(projects),
                    "truncated": truncated,
                    "container_inventory": inventory_state,
                    "container_inventory_truncated": inventory_truncated,
                    "cache_seconds": self._cache_seconds,
                },
                "warnings": root_warnings + scan_warnings + inventory_warnings,
            }
            self._cache = result
            self._cache_at = now
            return dict(result)
