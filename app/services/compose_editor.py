from __future__ import annotations

import copy
import errno
import hashlib
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml
from yaml.events import AliasEvent, CollectionEndEvent, CollectionStartEvent

from app.services.compose_discovery import COMPOSE_FILENAMES, ComposeProjectDiscovery

MAX_COMPOSE_BYTES = 1024 * 1024
MAX_BACKUPS_PER_FILE = 10
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class ComposeEditorError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400, **details: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details


class DuplicateKeyLoader(yaml.SafeLoader):
    # Compose follows YAML 1.2 boolean spelling: only true/false are booleans.
    yaml_implicit_resolvers = copy.deepcopy(yaml.SafeLoader.yaml_implicit_resolvers)

    def flatten_mapping(self, node: yaml.MappingNode) -> None:
        merge = []
        index = 0
        while index < len(node.value):
            key_node, value_node = node.value[index]
            if key_node.tag == "tag:yaml.org,2002:merge":
                del node.value[index]
                if isinstance(value_node, yaml.MappingNode):
                    self.flatten_mapping(value_node)
                    merge.extend(value_node.value)
                elif isinstance(value_node, yaml.SequenceNode):
                    merged_maps = []
                    for subnode in value_node.value:
                        if not isinstance(subnode, yaml.MappingNode):
                            raise yaml.constructor.ConstructorError(
                                "while constructing a mapping", node.start_mark,
                                "expected a mapping for merging, but found a non-mapping", subnode.start_mark,
                            )
                        self.flatten_mapping(subnode)
                        merged_maps.append(subnode.value)
                    merged_maps.reverse()
                    for values in merged_maps:
                        merge.extend(values)
                else:
                    raise yaml.constructor.ConstructorError(
                        "while constructing a mapping", node.start_mark,
                        "expected a mapping or list of mappings for merging", value_node.start_mark,
                    )
            elif key_node.tag == "tag:yaml.org,2002:value":
                key_node.tag = "tag:yaml.org,2002:str"
                index += 1
            else:
                index += 1
        if merge:
            node.value = merge + node.value
            node._merged_pair_ids = {id(pair) for pair in merge}


def _construct_mapping(loader: DuplicateKeyLoader, node: yaml.MappingNode, deep: bool = False) -> dict:
    loader.flatten_mapping(node)
    merged_ids = getattr(node, "_merged_pair_ids", set())
    mapping: dict[Any, Any] = {}
    merged_keys: set[Any] = set()
    explicit_keys: set[Any] = set()
    for pair in node.value:
        key_node, value_node = pair
        key = loader.construct_object(key_node, deep=deep)
        try:
            duplicate = key in mapping
        except TypeError:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping", node.start_mark,
                "unhashable mapping key", key_node.start_mark,
            )
        is_merged = id(pair) in merged_ids
        value = loader.construct_object(value_node, deep=deep)
        if duplicate:
            if is_merged:
                # YAML merge precedence: the first merged mapping wins.
                continue
            if key in merged_keys and key not in explicit_keys:
                # Explicit values override values supplied through a merge key.
                mapping[key] = value
                merged_keys.discard(key)
                explicit_keys.add(key)
                continue
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping", node.start_mark,
                "duplicate mapping key", key_node.start_mark,
            )
        mapping[key] = value
        if is_merged:
            merged_keys.add(key)
        else:
            explicit_keys.add(key)
    return mapping


for _first_char, _resolvers in list(DuplicateKeyLoader.yaml_implicit_resolvers.items()):
    DuplicateKeyLoader.yaml_implicit_resolvers[_first_char] = [
        (_tag, _regexp) for _tag, _regexp in _resolvers
        if _tag != "tag:yaml.org,2002:bool"
    ]
DuplicateKeyLoader.add_implicit_resolver(
    "tag:yaml.org,2002:bool",
    re.compile(r"^(?:true|false)$", re.IGNORECASE),
    list("tTfF"),
)
DuplicateKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_mapping,
)


def _is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def _utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def _safe_file_name(name: str | None) -> str | None:
    if name is None:
        return None
    if name not in COMPOSE_FILENAMES or Path(name).name != name:
        raise ComposeEditorError("invalid_compose_filename", "Only supported Compose filenames can be edited", 422)
    return name


def _read_regular_file(path: Path) -> tuple[bytes, os.stat_result]:
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        raise ComposeEditorError("compose_file_not_found", "Compose file was not found", 404)
    except OSError as exc:
        if getattr(exc, "errno", None) == errno.ELOOP:
            raise ComposeEditorError("compose_file_symlink_rejected", "Symbolic-link Compose files are not supported", 403)
        raise ComposeEditorError("compose_file_unreadable", "Compose file cannot be read", 403)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ComposeEditorError("compose_file_not_regular", "Compose target is not a regular file", 422)
        if info.st_size > MAX_COMPOSE_BYTES:
            raise ComposeEditorError("compose_file_too_large", "Compose file exceeds the 1 MiB limit", 413)
        chunks: list[bytes] = []
        remaining = MAX_COMPOSE_BYTES + 1
        while remaining > 0:
            chunk = os.read(fd, min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        data = b"".join(chunks)
        if len(data) > MAX_COMPOSE_BYTES:
            raise ComposeEditorError("compose_file_too_large", "Compose file exceeds the 1 MiB limit", 413)
        return data, info
    finally:
        os.close(fd)


def validate_compose_yaml(content: str) -> dict[str, Any]:
    if not isinstance(content, str):
        raise ComposeEditorError("invalid_content", "Compose content must be text", 422)
    try:
        encoded = content.encode("utf-8")
    except UnicodeEncodeError:
        raise ComposeEditorError("invalid_encoding", "Compose content must be valid UTF-8", 422)
    if not encoded or not content.strip():
        raise ComposeEditorError("empty_compose_file", "Compose YAML cannot be empty", 422)
    if len(encoded) > MAX_COMPOSE_BYTES:
        raise ComposeEditorError("compose_file_too_large", "Compose file exceeds the 1 MiB limit", 413)
    if "\x00" in content:
        raise ComposeEditorError("invalid_encoding", "Compose YAML contains a NUL byte", 422)
    try:
        alias_count = 0
        nesting_depth = 0
        for event in yaml.parse(content, Loader=DuplicateKeyLoader):
            if isinstance(event, AliasEvent):
                alias_count += 1
                if alias_count > 256:
                    raise ComposeEditorError("yaml_too_complex", "Compose YAML contains too many aliases", 422)
            elif isinstance(event, CollectionStartEvent):
                nesting_depth += 1
                if nesting_depth > 64:
                    raise ComposeEditorError("yaml_too_complex", "Compose YAML nesting exceeds the safety limit", 422)
            elif isinstance(event, CollectionEndEvent):
                nesting_depth = max(0, nesting_depth - 1)
        document = yaml.load(content, Loader=DuplicateKeyLoader)
    except ComposeEditorError:
        raise
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None) or getattr(exc, "context_mark", None)
        details = {}
        if mark is not None:
            details = {"line": int(mark.line) + 1, "column": int(mark.column) + 1}
        problem = getattr(exc, "problem", "") or "YAML syntax error"
        if "duplicate mapping key" in str(problem):
            code, message = "duplicate_yaml_key", "Compose YAML contains a duplicate key"
        else:
            code, message = "invalid_yaml", "Compose YAML syntax is invalid"
        raise ComposeEditorError(code, message, 422, **details)
    except Exception:
        raise ComposeEditorError("invalid_yaml", "Compose YAML could not be parsed", 422)

    if not isinstance(document, dict):
        raise ComposeEditorError("invalid_compose_document", "Compose document must be a YAML mapping", 422)
    services = document.get("services")
    if not isinstance(services, dict) or not services:
        raise ComposeEditorError("services_required", "Compose document must contain a non-empty services mapping", 422)
    for service_name, service_config in services.items():
        if not isinstance(service_name, str) or not service_name.strip():
            raise ComposeEditorError("invalid_service_name", "Every Compose service must have a text name", 422)
        if not isinstance(service_config, dict):
            raise ComposeEditorError("invalid_service_definition", "Every Compose service definition must be a mapping", 422)
    for section in ("networks", "volumes", "configs", "secrets"):
        if section in document and document[section] is not None and not isinstance(document[section], dict):
            raise ComposeEditorError("invalid_compose_section", f"Compose {section} section must be a mapping", 422, section=section)
    return {
        "valid": True,
        "services": sorted(services.keys(), key=str.casefold),
        "service_count": len(services),
        "validation_level": "yaml_syntax_and_compose_structure",
    }


class ComposeProjectEditor:
    """Admin-only Compose YAML editor with explicit writable-root allowlisting.

    Saving is allowed below QNAP_COMPOSE_WRITABLE_ROOTS (default: the Compose
    folders) and only where the folder is actually mounted writable.
    Backups are stored under the application's persistent data directory,
    never inside the user's Compose project directory.
    """

    def __init__(
        self,
        writable_roots: list[str] | tuple[str, ...] | None = None,
        share_base: str | Path = "/share",
        data_dir: str | Path | None = None,
        compose_cli: str | None = None,
        cli_timeout: float = 20.0,
    ) -> None:
        if writable_roots is None:
            # Unset means "the Compose folders": saving still needs the folder to be
            # mounted writable, which the default docker-compose.yml does.
            raw = os.environ.get("QNAP_COMPOSE_WRITABLE_ROOTS")
            if raw is None:
                from app.services.compose_discovery import DEFAULT_COMPOSE_ROOTS
                raw = os.environ.get("QNAP_COMPOSE_ROOTS", DEFAULT_COMPOSE_ROOTS)
            writable_roots = [item.strip() for item in raw.split(os.pathsep) if item.strip()]
        self._configured_writable_roots = tuple(str(item) for item in writable_roots)
        self._share_base = Path(share_base)
        self._data_dir = Path(data_dir or os.environ.get("QNAP_DATA_DIR", "/data"))
        self._compose_cli = compose_cli
        self._cli_timeout = max(1.0, min(float(cli_timeout), 60.0))

    @classmethod
    def from_environment(cls) -> "ComposeProjectEditor":
        return cls()

    def _resolved_roots(self) -> list[Path]:
        try:
            share = self._share_base.resolve(strict=True)
        except OSError:
            return []
        if not share.is_dir():
            return []
        roots: list[Path] = []
        seen: set[str] = set()
        for raw in self._configured_writable_roots:
            candidate = Path(raw)
            if not candidate.is_absolute() or ".." in candidate.parts:
                continue
            try:
                resolved = candidate.resolve(strict=True)
            except OSError:
                continue
            if not resolved.is_dir() or not _is_relative_to(resolved, share):
                continue
            key = str(resolved)
            if key not in seen:
                seen.add(key)
                roots.append(resolved)
        return roots

    def _resolve_project(self, project_id: str, discovery: ComposeProjectDiscovery, engine: Any) -> dict[str, Any]:
        if not re.fullmatch(r"[0-9a-f]{20}", project_id or ""):
            raise ComposeEditorError("invalid_project_id", "Invalid Compose project identifier", 422)
        result = discovery.discover(engine=engine, force=True)
        for project in result.get("projects", []):
            if project.get("project_id") == project_id:
                if project.get("files_reachable") is False:
                    raise ComposeEditorError(
                        "project_files_not_mounted",
                        "This project's folder is not mounted into the panel; add the volume line shown and redeploy",
                        409,
                        mount_hint=project.get("mount_hint", ""),
                    )
                directory = Path(str(project.get("directory", "")))
                try:
                    canonical = directory.resolve(strict=True)
                except OSError:
                    raise ComposeEditorError("project_directory_unavailable", "Compose project directory is unavailable", 404)
                if not canonical.is_dir() or canonical != directory:
                    raise ComposeEditorError("project_path_changed", "Compose project path changed; refresh discovery", 409)
                return project
        raise ComposeEditorError("compose_project_not_found", "Compose project was not found; refresh discovery", 404)

    def _compose_path(self, project: dict[str, Any], filename: str | None) -> tuple[Path, str]:
        available = [
            item.get("name") for item in project.get("compose_files", [])
            if isinstance(item, dict) and item.get("name") in COMPOSE_FILENAMES
        ]
        selected = _safe_file_name(filename)
        if selected is None:
            if len(available) != 1:
                raise ComposeEditorError(
                    "compose_file_selection_required" if available else "compose_file_not_found",
                    "Select one Compose file explicitly" if available else "No supported Compose file was found",
                    409 if available else 404,
                    available_files=available,
                )
            selected = available[0]
        if selected not in available:
            raise ComposeEditorError("compose_file_not_found", "Selected Compose file was not found in this project", 404, available_files=available)
        directory = Path(project["directory"])
        path = directory / selected
        try:
            info = path.lstat()
        except OSError:
            raise ComposeEditorError("compose_file_not_found", "Compose file was not found", 404)
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
            raise ComposeEditorError("compose_file_symlink_rejected", "Symbolic-link or non-regular Compose files are not supported", 403)
        return path, selected

    def _writable_state(self, directory: Path) -> tuple[bool, bool, list[Path]]:
        roots = self._resolved_roots()
        allowlisted = any(_is_relative_to(directory, root) for root in roots)
        if not allowlisted:
            return False, False, roots
        try:
            flags = os.statvfs(directory).f_flag
            mount_writable = not bool(flags & getattr(os, "ST_RDONLY", 1)) and os.access(directory, os.W_OK)
        except OSError:
            mount_writable = False
        return True, mount_writable, roots

    def read_yaml(self, project_id: str, discovery: ComposeProjectDiscovery, engine: Any = None, filename: str | None = None) -> dict[str, Any]:
        project = self._resolve_project(project_id, discovery, engine)
        path, selected = self._compose_path(project, filename)
        content, info = _read_regular_file(path)
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError:
            raise ComposeEditorError("invalid_encoding", "Compose file is not valid UTF-8", 422)
        allowlisted, mount_writable, _ = self._writable_state(Path(project["directory"]))
        writable = allowlisted and mount_writable
        return {
            "project_id": project_id,
            "project_name": project.get("project_name", ""),
            "file": selected,
            "content": text,
            "sha256": hashlib.sha256(content).hexdigest(),
            "size_bytes": len(content),
            "modified_at": datetime.fromtimestamp(info.st_mtime, timezone.utc).isoformat(timespec="seconds"),
            "writable": writable,
            "save_enabled": writable,
            "env_file_content_exposed": False,
        }

    def _compose_cli_command(self) -> list[str] | None:
        configured = self._compose_cli or os.environ.get("QNAP_COMPOSE_CLI", "").strip()
        if configured:
            path = Path(configured)
            if not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
                return None
            if path.name == "docker":
                return [str(path), "compose"]
            return [str(path)]
        docker = shutil.which("docker")
        if docker:
            return [docker, "compose"]
        docker_compose = shutil.which("docker-compose")
        if docker_compose:
            return [docker_compose]
        return None

    def _run_compose_cli(self, content: str, project_directory: Path) -> dict[str, Any]:
        command = self._compose_cli_command()
        if command is None:
            return {"status": "unavailable", "message": "Docker Compose CLI is not installed in the application container"}
        try:
            self._data_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", suffix=".yaml", prefix="compose-validate-",
                dir=str(self._data_dir), delete=False,
            ) as handle:
                temp_path = Path(handle.name)
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            args = command + ["-f", str(temp_path), "--project-directory", str(project_directory), "config", "--quiet"]
            result = subprocess.run(
                args, cwd=str(project_directory), stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=self._cli_timeout, check=False, shell=False,
            )
            if result.returncode == 0:
                return {"status": "passed", "message": "Docker Compose config validation passed"}
            return {"status": "failed", "message": "Docker Compose config validation failed", "exit_code": result.returncode}
        except subprocess.TimeoutExpired:
            return {"status": "timeout", "message": "Docker Compose config validation timed out"}
        except OSError:
            return {"status": "unavailable", "message": "Docker Compose CLI could not be executed"}
        finally:
            if "temp_path" in locals():
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    pass

    def validate_yaml(
        self, project_id: str, discovery: ComposeProjectDiscovery, engine: Any = None,
        filename: str | None = None, content: str | None = None,
    ) -> dict[str, Any]:
        project = self._resolve_project(project_id, discovery, engine)
        path, selected = self._compose_path(project, filename)
        if content is None:
            raw, _ = _read_regular_file(path)
            try:
                content = raw.decode("utf-8")
            except UnicodeDecodeError:
                raise ComposeEditorError("invalid_encoding", "Compose file is not valid UTF-8", 422)
        structural = validate_compose_yaml(content)
        cli = self._run_compose_cli(content, Path(project["directory"]))
        return {
            "project_id": project_id,
            "file": selected,
            **structural,
            "compose_cli": cli,
            "fully_validated": cli.get("status") == "passed",
            "save_allowed": structural["valid"] and cli.get("status") != "failed",
        }

    def _backup_file(self, project_id: str, filename: str, original: bytes) -> Path:
        self._data_dir.mkdir(parents=True, exist_ok=True)
        data_root = self._data_dir.resolve(strict=True)
        backup_base = data_root / "compose-backups"
        if backup_base.is_symlink():
            raise OSError("Compose backup directory must not be a symlink")
        backup_base.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(backup_base, 0o700)
        backup_root = backup_base / project_id
        if backup_root.is_symlink():
            raise OSError("Compose project backup directory must not be a symlink")
        backup_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(backup_root, 0o700)
        stem = Path(filename).stem
        backup_path = backup_root / f"{stem}-{_utc_stamp()}-{hashlib.sha256(original).hexdigest()[:12]}.bak"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        fd = os.open(backup_path, flags, 0o600)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(original)
                handle.flush()
                os.fsync(handle.fileno())
        except Exception:
            backup_path.unlink(missing_ok=True)
            raise
        return backup_path

    def _prune_backups(self, project_id: str, filename: str) -> None:
        try:
            data_root = self._data_dir.resolve(strict=True)
            backup_base = data_root / "compose-backups"
            if backup_base.is_symlink():
                return
            backup_root = backup_base / project_id
            if backup_root.is_symlink() or not backup_root.is_dir():
                return
            stem = Path(filename).stem
            backups = sorted(
                backup_root.glob(f"{stem}-*.bak"),
                key=lambda item: item.stat().st_mtime,
                reverse=True,
            )
        except OSError:
            return
        for old in backups[MAX_BACKUPS_PER_FILE:]:
            try:
                old.unlink()
            except OSError:
                pass

    def save_yaml(
        self, project_id: str, discovery: ComposeProjectDiscovery, engine: Any = None,
        filename: str | None = None, content: str = "", expected_sha256: str = "",
    ) -> dict[str, Any]:
        project = self._resolve_project(project_id, discovery, engine)
        path, selected = self._compose_path(project, filename)
        directory = Path(project["directory"])
        allowlisted, mount_writable, roots = self._writable_state(directory)
        if not allowlisted:
            raise ComposeEditorError(
                "compose_root_read_only",
                "Saving is disabled. Add this directory or a parent directory to QNAP_COMPOSE_WRITABLE_ROOTS",
                403,
            )
        if not mount_writable:
            raise ComposeEditorError(
                "compose_mount_read_only",
                "The approved Compose directory is not mounted read-write inside the monitoring container",
                403,
            )
        if not _SHA256_RE.fullmatch(expected_sha256 or ""):
            raise ComposeEditorError("expected_sha256_required", "A valid SHA-256 from the last read is required", 422)
        structural = validate_compose_yaml(content)
        cli = self._run_compose_cli(content, directory)
        if cli.get("status") == "failed":
            raise ComposeEditorError("compose_config_invalid", "Docker Compose config validation failed; file was not saved", 422)

        current, info = _read_regular_file(path)
        current_hash = hashlib.sha256(current).hexdigest()
        if current_hash != expected_sha256:
            raise ComposeEditorError(
                "compose_file_conflict",
                "Compose file changed since it was opened. Reload it before saving to avoid overwriting newer changes.",
                409,
                current_sha256=current_hash,
            )

        try:
            backup_path = self._backup_file(project_id, selected, current)
        except OSError:
            raise ComposeEditorError("compose_backup_failed", "A private backup could not be created; the original file was not changed", 500)
        encoded = content.encode("utf-8")
        temp_fd = None
        temp_path: Path | None = None
        try:
            temp_fd, temp_name = tempfile.mkstemp(prefix=".compose-save-", suffix=".tmp", dir=str(directory))
            temp_path = Path(temp_name)
            os.fchmod(temp_fd, stat.S_IMODE(info.st_mode))
            with os.fdopen(temp_fd, "wb") as handle:
                temp_fd = None
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            # Re-check that the destination is still a regular file and is not a symlink.
            latest_info = path.lstat()
            if stat.S_ISLNK(latest_info.st_mode) or not stat.S_ISREG(latest_info.st_mode):
                raise ComposeEditorError("compose_file_changed", "Compose target changed during save; no file was replaced", 409)
            latest_bytes, _ = _read_regular_file(path)
            if hashlib.sha256(latest_bytes).hexdigest() != expected_sha256:
                raise ComposeEditorError("compose_file_conflict", "Compose file changed during save; no file was replaced", 409)
            os.replace(temp_path, path)
            temp_path = None
            self._prune_backups(project_id, selected)
            try:
                dir_fd = os.open(directory, os.O_RDONLY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
            except OSError:
                pass
        except ComposeEditorError:
            raise
        except OSError:
            raise ComposeEditorError("compose_save_failed", "Compose file could not be saved; the previous file was preserved", 500)
        finally:
            if temp_fd is not None:
                os.close(temp_fd)
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)

        new_hash = hashlib.sha256(encoded).hexdigest()
        return {
            "saved": True,
            "project_id": project_id,
            "file": selected,
            "sha256": new_hash,
            "size_bytes": len(encoded),
            "backup_created": True,
            "backup_id": backup_path.name,
            "validation": structural,
            "compose_cli": cli,
            "fully_validated": cli.get("status") == "passed",
        }
