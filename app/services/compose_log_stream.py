from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable

from app.services.compose_operations import ComposeOperationError
from app.services.compose_service_operations import (
    MAX_SERVICE_LOG_TAIL,
    _redact_log_text,
    _safe_service_name,
)

MAX_STREAM_SECONDS = 300
MAX_STREAM_BYTES = 2 * 1024 * 1024
MAX_STREAM_LINE_CHARS = 16 * 1024
HEARTBEAT_SECONDS = 15
ALLOWED_SINCE = {"1m", "5m", "15m", "1h", "6h", "24h", "7d"}


@dataclass(frozen=True)
class ComposeLogStreamSpec:
    project_id: str
    project_name: str
    service: str
    filename: str
    command: tuple[str, ...]
    directory: Path
    environment: dict[str, str]
    tail: int
    timestamps: bool
    since: str | None
    duration_seconds: int


def _sse(event: str, payload: dict[str, Any] | None = None) -> str:
    if payload is None:
        return f"event: {event}\ndata: {{}}\n\n"
    return "event: " + event + "\ndata: " + json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n\n"


class ComposeLogStreamOperations:
    """Bounded Server-Sent Events stream for one validated Compose service."""

    def __init__(self, compose_service_operations: Any) -> None:
        self.service = compose_service_operations
        self.project_operations = compose_service_operations.project_operations

    def prepare(
        self,
        project_id: str,
        service_name: str,
        filename: str | None = None,
        *,
        tail: int = 200,
        timestamps: bool = True,
        since: str | None = None,
        duration_seconds: int = 300,
    ) -> ComposeLogStreamSpec:
        service_name = _safe_service_name(service_name)
        if since is not None and since not in ALLOWED_SINCE:
            raise ComposeOperationError("invalid_log_since", "since must be one of the supported recent time ranges", 422)
        try:
            bounded_tail = max(1, min(int(tail), MAX_SERVICE_LOG_TAIL))
        except (TypeError, ValueError):
            bounded_tail = 200
        try:
            bounded_duration = max(1, min(int(duration_seconds), MAX_STREAM_SECONDS))
        except (TypeError, ValueError):
            bounded_duration = MAX_STREAM_SECONDS

        project, path, selected, inventory, _dependencies = self.service._load_project(project_id, filename)
        if service_name not in inventory.get("names", []):
            raise ComposeOperationError(
                "compose_service_not_found",
                "Service was not found in the selected Compose project",
                404,
            )

        # _load_project resolves the project and selected file through the approved
        # Compose root. Resolve again immediately before process creation to avoid
        # trusting any path that may have changed after discovery.
        current_project, current_path, current_selected = self.project_operations._resolve_target(project_id, selected)
        directory = current_path.parent
        if current_path.resolve() != path.resolve() or current_selected != selected:
            raise ComposeOperationError("project_path_changed", "Compose project changed; refresh discovery", 409)

        base = self.project_operations._compose_base(directory, selected, current_project)
        command = base + ["logs", "--no-color", "--follow", "--tail", str(bounded_tail)]
        if timestamps:
            command.append("--timestamps")
        if since:
            command.extend(["--since", since])
        command.append(service_name)

        return ComposeLogStreamSpec(
            project_id=project_id,
            project_name=str(project.get("project_name", ""))[:128],
            service=service_name,
            filename=selected,
            command=tuple(command),
            directory=directory,
            environment=self.project_operations._docker_environment(),
            tail=bounded_tail,
            timestamps=bool(timestamps),
            since=since,
            duration_seconds=bounded_duration,
        )

    async def _stop_process(self, process: Any) -> None:
        if getattr(process, "returncode", None) is not None:
            return
        try:
            process.terminate()
        except (ProcessLookupError, AttributeError):
            pass
        try:
            await asyncio.wait_for(process.wait(), timeout=5)
        except asyncio.TimeoutError:
            try:
                process.kill()
            except (ProcessLookupError, AttributeError):
                pass
            try:
                await asyncio.wait_for(process.wait(), timeout=5)
            except asyncio.TimeoutError:
                pass

    async def stream(
        self,
        spec: ComposeLogStreamSpec,
        *,
        is_disconnected: Callable[[], Awaitable[bool]] | None = None,
    ) -> AsyncIterator[str]:
        process = None
        pending = bytearray()
        total_bytes = 0
        started = time.monotonic()
        stop_reason = "completed"

        async def emit_line(raw_line: bytes) -> str:
            text = raw_line.decode("utf-8", errors="replace").rstrip("\r")
            text = _redact_log_text(text)
            if len(text) > MAX_STREAM_LINE_CHARS:
                text = text[:MAX_STREAM_LINE_CHARS] + " [line truncated]"
            return _sse("log", {"line": text})

        try:
            process = await asyncio.create_subprocess_exec(
                *spec.command,
                cwd=str(spec.directory),
                env=spec.environment,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            yield _sse("ready", {
                "project_id": spec.project_id,
                "project_name": spec.project_name,
                "service": spec.service,
                "file": spec.filename,
                "tail": spec.tail,
                "timestamps": spec.timestamps,
                "since": spec.since,
                "max_duration_seconds": spec.duration_seconds,
                "max_stream_bytes": MAX_STREAM_BYTES,
                "redaction": "best_effort_common_patterns",
            })

            while True:
                if is_disconnected is not None and await is_disconnected():
                    stop_reason = "client_disconnected"
                    break
                elapsed = time.monotonic() - started
                if elapsed >= spec.duration_seconds:
                    stop_reason = "duration_limit"
                    break
                try:
                    chunk = await asyncio.wait_for(
                        process.stdout.read(8192),
                        timeout=min(HEARTBEAT_SECONDS, max(0.1, spec.duration_seconds - elapsed)),
                    )
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
                    continue

                if not chunk:
                    break

                remaining = MAX_STREAM_BYTES - total_bytes
                accepted = chunk[:max(0, remaining)]
                total_bytes += len(accepted)
                pending.extend(accepted)

                while True:
                    newline = pending.find(b"\n")
                    if newline < 0:
                        break
                    line = bytes(pending[:newline])
                    del pending[:newline + 1]
                    yield await emit_line(line)

                if len(accepted) < len(chunk) or total_bytes >= MAX_STREAM_BYTES:
                    stop_reason = "byte_limit"
                    break

            if pending:
                yield await emit_line(bytes(pending))
                pending.clear()

            if stop_reason in {"duration_limit", "byte_limit"}:
                await self._stop_process(process)
                yield _sse("limit", {"reason": stop_reason, "bytes_sent": total_bytes})
            elif stop_reason == "client_disconnected":
                await self._stop_process(process)
            else:
                try:
                    await asyncio.wait_for(process.wait(), timeout=5)
                except asyncio.TimeoutError:
                    await self._stop_process(process)
                    stop_reason = "process_timeout"

            return_code = getattr(process, "returncode", None)
            if stop_reason == "completed" and return_code not in (0, None):
                yield _sse("error", {"code": "compose_service_log_stream_failed", "message": "Compose log stream ended with an error; stderr is suppressed"})
            yield _sse("done", {"reason": stop_reason, "bytes_sent": total_bytes, "exit_code": return_code})
        except asyncio.CancelledError:
            if process is not None:
                await self._stop_process(process)
            raise
        except OSError:
            yield _sse("error", {"code": "compose_cli_execution_failed", "message": "Docker Compose CLI could not be executed"})
            yield _sse("done", {"reason": "execution_failed", "bytes_sent": total_bytes})
        finally:
            if process is not None and getattr(process, "returncode", None) is None:
                await self._stop_process(process)
