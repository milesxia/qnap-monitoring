"""New Compose projects, project .env files, and taking over plain containers."""
from __future__ import annotations

import asyncio
import hashlib
import os
import re
import stat
import tempfile
import time
from pathlib import Path
from typing import Any

from app.services.compose_editor import ComposeEditorError, _read_regular_file, validate_compose_yaml
from app.services.compose_generate import ComposeGenerateError, generate
from app.services.compose_operations import ComposeOperationError
from app.services.docker_container_ops import is_management_container

PROJECT_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
MAX_ENV_BYTES = 64 * 1024
MAX_YAML_BYTES = 512 * 1024


def _write_new_file(path: Path, data: bytes, mode: int) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


class ComposeProjectManager:
    def __init__(self, engine: Any, discovery: Any, editor: Any, operations: Any):
        self.engine = engine
        self.discovery = discovery
        self.editor = editor
        self.operations = operations

    # ---- where new projects go -------------------------------------------------
    def writable_roots(self) -> list[dict[str, Any]]:
        roots = []
        for root in self.editor._resolved_roots():
            _allowed, writable, _ = self.editor._writable_state(root)
            roots.append({"path": str(root), "writable": bool(writable)})
        return roots

    def _target_directory(self, name: str, root: str | None) -> Path:
        if not PROJECT_NAME_RE.fullmatch(name or ""):
            raise ComposeEditorError("invalid_project_name", "Use lowercase letters, digits, - and _ (at most 64)", 422)
        choices = [item for item in self.writable_roots() if item["writable"]]
        if root:
            choices = [item for item in choices if item["path"] == root]
        if not choices:
            raise ComposeEditorError("compose_root_read_only", "No writable Compose folder is mounted; check the mount inspection page", 403)
        directory = Path(choices[0]["path"]) / name
        if directory.exists():
            raise ComposeEditorError("project_exists", "A folder with this name already exists", 409)
        return directory

    # ---- new project -------------------------------------------------------------
    def create_project(self, name: str, content: str, env: str = "", root: str | None = None) -> dict[str, Any]:
        if len(content.encode("utf-8")) > MAX_YAML_BYTES:
            raise ComposeEditorError("compose_file_too_large", "Compose file is too large", 413)
        if len(env.encode("utf-8")) > MAX_ENV_BYTES:
            raise ComposeEditorError("env_file_too_large", ".env file is too large", 413)
        structural = validate_compose_yaml(content)
        if not structural.get("services"):
            raise ComposeEditorError("services_required", "Compose document has no services", 422)
        directory = self._target_directory(name, root)
        directory.mkdir(mode=0o755)
        try:
            if env:
                _write_new_file(directory / ".env", env.encode("utf-8"), 0o600)
            cli = self.editor._run_compose_cli(content, directory)
            if cli.get("status") == "failed":
                raise ComposeEditorError("compose_config_invalid", "Docker Compose config validation failed; nothing was created", 422)
            _write_new_file(directory / "docker-compose.yml", content.encode("utf-8"), 0o644)
        except Exception:
            for child in directory.iterdir():
                child.unlink(missing_ok=True)
            directory.rmdir()
            raise
        canonical = directory.resolve(strict=True)
        self.discovery.discover(engine=self.engine, force=True)
        return {
            "created": True,
            "project_id": hashlib.sha256(str(canonical).encode("utf-8")).hexdigest()[:20],
            "project_name": name,
            "directory": str(canonical),
            "services": structural.get("services", []),
        }

    # ---- .env (admins only: it usually holds passwords) ---------------------------
    def _project_directory(self, project_id: str) -> Path:
        project = self.editor._resolve_project(project_id, self.discovery, self.engine)
        return Path(project["directory"])

    def read_env(self, project_id: str) -> dict[str, Any]:
        path = self._project_directory(project_id) / ".env"
        if not path.exists():
            return {"project_id": project_id, "exists": False, "content": "", "sha256": ""}
        raw, _ = _read_regular_file(path)
        if len(raw) > MAX_ENV_BYTES:
            raise ComposeEditorError("env_file_too_large", ".env file is too large to edit here", 413)
        return {"project_id": project_id, "exists": True, "content": raw.decode("utf-8", errors="replace"),
                "sha256": hashlib.sha256(raw).hexdigest()}

    def save_env(self, project_id: str, content: str, expected_sha256: str = "") -> dict[str, Any]:
        directory = self._project_directory(project_id)
        allowed, writable, _ = self.editor._writable_state(directory)
        if not (allowed and writable):
            raise ComposeEditorError("compose_mount_read_only", "This project's folder is not mounted read-write", 403)
        encoded = content.encode("utf-8")
        if len(encoded) > MAX_ENV_BYTES:
            raise ComposeEditorError("env_file_too_large", ".env file is too large", 413)
        path = directory / ".env"
        if path.exists():
            current, info = _read_regular_file(path)
            if hashlib.sha256(current).hexdigest() != expected_sha256:
                raise ComposeEditorError("env_file_conflict", ".env changed since it was opened; reload it first", 409)
            self.editor._backup_file(project_id, ".env", current)
            mode = stat.S_IMODE(info.st_mode)
        elif expected_sha256:
            raise ComposeEditorError("env_file_conflict", ".env was deleted since it was opened; reload it first", 409)
        else:
            mode = 0o600
        fd, temp_name = tempfile.mkstemp(prefix=".env-save-", dir=str(directory))
        try:
            os.fchmod(fd, mode)
            with os.fdopen(fd, "wb") as handle:
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, path)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
        return {"saved": True, "project_id": project_id, "sha256": hashlib.sha256(encoded).hexdigest()}

    # ---- taking over a plain container ---------------------------------------------
    def preview_takeover(self, container_id: str) -> dict[str, Any]:
        inspect = self.engine.inspect_container_raw(container_id)
        name = str(inspect.get("Name", "")).lstrip("/")
        if is_management_container(str(inspect.get("Id", "")), name):
            raise ComposeGenerateError("management_container_protected", "The monitoring container cannot take itself over")
        image_ref = str(inspect.get("Image") or _dict_get(inspect, "Config", "Image"))
        try:
            image = self.engine.inspect_image_raw(image_ref)
        except Exception:
            image = {}
        result = generate(inspect, image)
        directory = self._target_directory(result["service"], None)
        return {**result, "container_id": str(inspect.get("Id", "")), "directory": str(directory),
                "running": bool(_dict_get(inspect, "State", "Running"))}

    def register(self, tasks: Any) -> None:
        tasks.register_handler("compose.takeover", self._takeover)

    def _staging_path(self, container_id: str) -> Path:
        folder = Path(self.editor._data_dir) / "compose-takeover"
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        return folder / f"{self.engine.validate_container_id(container_id)}.yml"

    def stage_takeover_yaml(self, container_id: str, content: str) -> None:
        """Keep an edited file out of the task queue: task requests are stored and
        shown to operators, and this file holds the container's environment values."""
        if len(content.encode("utf-8")) > MAX_YAML_BYTES or not validate_compose_yaml(content).get("valid"):
            raise ComposeEditorError("compose_config_invalid", "Compose file is not valid", 422)
        path = self._staging_path(container_id)
        path.unlink(missing_ok=True)
        _write_new_file(path, content.encode("utf-8"), 0o600)

    async def _takeover(self, request: dict[str, Any], progress) -> dict[str, Any]:
        """Replace a plain container with the same container run by Compose.

        The old container is stopped and renamed first and is put back if
        anything fails; it is deleted only after the new one is running.
        Volumes and folders are never touched.
        """
        if request.get("confirm") is not True:
            raise ComposeOperationError("confirmation_required", "Taking over a container needs confirm=true", 400)
        self.operations._require_engine(mutations=True)
        container_id = self.engine.validate_container_id(request.get("container_id", ""))
        plan = await asyncio.to_thread(self.preview_takeover, container_id)
        if request.get("staged"):
            staged = self._staging_path(container_id)
            try:
                plan["yaml"] = staged.read_text(encoding="utf-8")
            except OSError as exc:
                raise ComposeOperationError("takeover_file_missing", "The edited Compose file is gone; open the dialog again", 409) from exc
            finally:
                staged.unlink(missing_ok=True)
        directory = Path(plan["directory"])
        await progress({"phase": "writing", "percent": 10})
        directory.mkdir(mode=0o755)
        compose_file = directory / "docker-compose.yml"
        _write_new_file(compose_file, plan["yaml"].encode("utf-8"), 0o644)
        base = self.operations._cli_command() + ["-p", plan["service"], "-f", "docker-compose.yml", "--project-directory", str(directory)]
        check = await asyncio.to_thread(self.operations._run_cli, base + ["config", "--quiet"], directory, timeout=60)
        if check.returncode != 0:
            compose_file.unlink(missing_ok=True)
            directory.rmdir()
            raise ComposeOperationError("compose_config_invalid", "The generated Compose file did not validate; the container was not touched", 422)

        old_id = plan["container_id"]
        old_name = plan["container_name"]
        parked = f"{old_name}-qm-takeover-{int(time.time())}"[:120]
        await progress({"phase": "stopping", "percent": 30})
        if plan["running"]:
            await asyncio.to_thread(self.engine.stop_container, old_id)
        await asyncio.to_thread(self.engine.rename_container, old_id, parked)
        await progress({"phase": "starting", "percent": 55})
        up = await asyncio.to_thread(self.operations._run_cli, base + ["up", "-d", "--no-build"], directory, timeout=600)
        if up.returncode != 0:
            await asyncio.to_thread(self.operations._run_cli, base + ["down"], directory, timeout=120)
            await asyncio.to_thread(self.engine.rename_container, old_id, old_name)
            if plan["running"]:
                await asyncio.to_thread(self.engine.start_container, old_id)
            raise ComposeOperationError(
                "takeover_failed",
                "Compose could not start the container; the original container was restored and the generated file kept for review",
                502,
                directory=str(directory),
            )
        await progress({"phase": "cleaning", "percent": 85})
        await asyncio.to_thread(self.engine.remove_container, old_id, True)
        self.discovery.discover(engine=self.engine, force=True)
        await progress({"phase": "completed", "percent": 100})
        return {"taken_over": True, "container_name": old_name, "directory": str(directory),
                "file": str(compose_file), "old_container_removed": True, "volumes_removed": False}


def _dict_get(document: dict, section: str, key: str) -> Any:
    value = document.get(section)
    return value.get(key) if isinstance(value, dict) else None
