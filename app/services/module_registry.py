from __future__ import annotations

import asyncio
import inspect
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

_NAME_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
_SENSITIVE_KEYS = ("password", "passwd", "token", "secret", "credential", "private_key", "api_key", "authorization")


def _safe_mapping(value: Any, depth: int = 0) -> Any:
    if depth > 4:
        return "[MAX_DEPTH]"
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for index, (key, item) in enumerate(value.items()):
            if index >= 50:
                result["_truncated"] = True
                break
            safe_key = str(key)[:80]
            if any(part in safe_key.lower().replace("-", "_") for part in _SENSITIVE_KEYS):
                result[safe_key] = "[REDACTED]"
            else:
                result[safe_key] = _safe_mapping(item, depth + 1)
        return result
    if isinstance(value, (list, tuple)):
        return [_safe_mapping(item, depth + 1) for item in value[:50]]
    if isinstance(value, (str, int, float, bool)) or value is None:
        if isinstance(value, str):
            return value[:256]
        if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
            return None
        return value
    return str(type(value).__name__)


@dataclass
class ModuleRecord:
    name: str
    start: Callable[[], Any] | None = None
    stop: Callable[[], Any] | None = None
    healthcheck: Callable[[], Any] | None = None
    dependencies: tuple[str, ...] = ()
    critical: bool = False
    state: str = "registered"
    error: str = ""
    started_at: int | None = None
    stopped_at: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class ModuleRegistry:
    """Small lifecycle registry for V11 services; no plugin imports or dynamic loading."""

    def __init__(self) -> None:
        self._modules: dict[str, ModuleRecord] = {}
        self._lock = asyncio.Lock()
        self._started_order: list[str] = []

    def register(
        self,
        name: str,
        *,
        start: Callable[[], Any] | None = None,
        stop: Callable[[], Any] | None = None,
        healthcheck: Callable[[], Any] | None = None,
        dependencies: tuple[str, ...] | list[str] = (),
        critical: bool = False,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        if not isinstance(name, str) or not _NAME_RE.fullmatch(name):
            raise ValueError("invalid module name")
        if name in self._modules:
            raise ValueError(f"module already registered: {name}")
        deps = tuple(dependencies)
        if name in deps or len(set(deps)) != len(deps):
            raise ValueError("invalid module dependencies")
        for callback in (start, stop, healthcheck):
            if callback is not None and not callable(callback):
                raise ValueError("module callbacks must be callable")
        if metadata is not None and not isinstance(metadata, dict):
            raise ValueError("module metadata must be an object")
        self._modules[name] = ModuleRecord(
            name=name,
            start=start,
            stop=stop,
            healthcheck=healthcheck,
            dependencies=deps,
            critical=bool(critical),
            metadata=dict(metadata or {}),
        )

    def _order(self) -> list[str]:
        ordered: list[str] = []
        temporary: set[str] = set()
        permanent: set[str] = set()

        def visit(name: str) -> None:
            if name in permanent:
                return
            if name in temporary:
                raise ValueError("module dependency cycle detected")
            if name not in self._modules:
                raise ValueError(f"unknown module dependency: {name}")
            temporary.add(name)
            for dependency in self._modules[name].dependencies:
                visit(dependency)
            temporary.remove(name)
            permanent.add(name)
            ordered.append(name)

        for module_name in self._modules:
            visit(module_name)
        return ordered

    @staticmethod
    async def _invoke(callback: Callable[[], Any] | None) -> Any:
        if callback is None:
            return None
        result = callback()
        if inspect.isawaitable(result):
            return await result
        return result

    async def start_all(self) -> dict[str, Any]:
        async with self._lock:
            order = self._order()
            newly_started: list[str] = []
            try:
                for name in order:
                    record = self._modules[name]
                    if record.state == "ready":
                        continue
                    if any(self._modules[dep].state != "ready" for dep in record.dependencies):
                        raise RuntimeError(f"dependencies are not ready for module: {name}")
                    record.state = "starting"
                    record.error = ""
                    await self._invoke(record.start)
                    record.state = "ready"
                    record.started_at = int(time.time())
                    record.stopped_at = None
                    newly_started.append(name)
                    if name not in self._started_order:
                        self._started_order.append(name)
            except Exception as exc:
                failed_name = name
                failed = self._modules[failed_name]
                failed.state = "failed"
                failed.error = type(exc).__name__
                try:
                    await self._invoke(failed.stop)
                except Exception as stop_exc:
                    failed.error = f"{type(exc).__name__}; cleanup {type(stop_exc).__name__}"
                for started_name in reversed(newly_started):
                    started = self._modules[started_name]
                    try:
                        await self._invoke(started.stop)
                        started.state = "stopped"
                        started.stopped_at = int(time.time())
                    except Exception as stop_exc:
                        started.state = "failed"
                        started.error = f"rollback {type(stop_exc).__name__}"
                self._started_order = [n for n in self._started_order if n not in newly_started]
                raise RuntimeError(f"module startup failed: {failed_name}") from exc
            return self.snapshot()

    async def stop_all(self) -> dict[str, Any]:
        async with self._lock:
            errors: list[str] = []
            for name in reversed(self._started_order[:]):
                record = self._modules[name]
                if record.state not in {"ready", "failed"}:
                    continue
                record.state = "stopping"
                try:
                    await self._invoke(record.stop)
                    record.state = "stopped"
                    record.error = ""
                    record.stopped_at = int(time.time())
                except Exception as exc:
                    record.state = "failed"
                    record.error = type(exc).__name__
                    errors.append(name)
            self._started_order.clear()
            result = self.snapshot()
            result["stop_errors"] = errors
            return result

    def snapshot(self) -> dict[str, Any]:
        modules: list[dict[str, Any]] = []
        for record in self._modules.values():
            health: dict[str, Any] = {}
            if record.state == "ready" and record.healthcheck is not None:
                try:
                    value = record.healthcheck()
                    if not inspect.isawaitable(value) and isinstance(value, dict):
                        health = _safe_mapping(value)
                    elif inspect.isawaitable(value):
                        close = getattr(value, "close", None)
                        if callable(close):
                            close()
                        health = {"available": False, "detail": "async healthcheck is not supported by synchronous snapshot"}
                except Exception as exc:
                    health = {"available": False, "error": type(exc).__name__}
            modules.append({
                "name": record.name,
                "state": record.state,
                "critical": record.critical,
                "dependencies": list(record.dependencies),
                "started_at": record.started_at,
                "stopped_at": record.stopped_at,
                "error": record.error,
                "health": health,
                "metadata": _safe_mapping(record.metadata),
            })
        states = [item["state"] for item in modules]
        overall = "ready" if all(state == "ready" for state in states) else (
            "failed" if any(state == "failed" for state in states) else "degraded"
        )
        return {"state": overall, "count": len(modules), "modules": modules}
