from __future__ import annotations

import asyncio
import functools
import inspect
import time
import uuid


_MARKER = "__qnap_t07_task_audit_wrapped__"


def _safe_text(value, limit=120):
    return str(value or "")[:limit]


def _task_id(args, kwargs):
    candidates = list(args) + list(kwargs.values())
    for value in candidates:
        if isinstance(value, dict):
            for key in ("task_id", "job_id", "id"):
                if value.get(key):
                    return _safe_text(value[key])
        else:
            for key in ("task_id", "job_id", "id"):
                try:
                    found = getattr(value, key, None)
                except Exception:
                    found = None
                if found:
                    return _safe_text(found)
    return str(uuid.uuid4())


def _operation(args, kwargs, handler):
    for key in ("operation", "name", "task_name", "key", "action"):
        if isinstance(kwargs.get(key), str) and kwargs[key]:
            return _safe_text(kwargs[key])
    for value in args:
        if isinstance(value, str) and value:
            return _safe_text(value)
    return _safe_text(getattr(handler, "__name__", "registered_task"))


def _emit(app, *, action, operation, task_id, result, duration_ms=0, error_code=""):
    try:
        center = getattr(getattr(app, "state", None), "security_center", None)
        store = getattr(center, "store", None)
        if store is None:
            return
        detail = {"task_id": task_id, "operation": operation, "duration_ms": int(max(0, duration_ms))}
        if error_code:
            detail["error_code"] = _safe_text(error_code, 80)
        store.audit(actor="system:task-worker", role="system", node="local", action=action,
                    target=operation, request_id="", result=result, detail=detail)
    except Exception:
        # The HTTP request has its own audit entry. A task-audit write failure
        # must not change the actual Docker/Compose operation result.
        try:
            app.state.security_task_audit_last_error = "task_audit_write_failed"
        except Exception:
            pass


def _wrap_handler(handler, app, operation):
    if not callable(handler) or getattr(handler, _MARKER, False):
        return handler
    if inspect.iscoroutinefunction(handler):
        @functools.wraps(handler)
        async def async_wrapper(*args, **kwargs):
            task_id = _task_id(args, kwargs)
            started = time.monotonic()
            _emit(app, action="task.started", operation=operation, task_id=task_id, result="started")
            try:
                result = await handler(*args, **kwargs)
                status = "succeeded"
                if isinstance(result, dict) and (result.get("success") is False or str(result.get("status", "")).lower() in {"failed", "error"}):
                    status = "failed"
                _emit(app, action="task." + status, operation=operation, task_id=task_id,
                      result=status, duration_ms=(time.monotonic() - started) * 1000)
                return result
            except asyncio.CancelledError:
                _emit(app, action="task.cancelled", operation=operation, task_id=task_id,
                      result="cancelled", duration_ms=(time.monotonic() - started) * 1000)
                raise
            except Exception as exc:
                _emit(app, action="task.failed", operation=operation, task_id=task_id,
                      result="failed", duration_ms=(time.monotonic() - started) * 1000,
                      error_code=type(exc).__name__)
                raise
        setattr(async_wrapper, _MARKER, True)
        return async_wrapper

    @functools.wraps(handler)
    def sync_wrapper(*args, **kwargs):
        task_id = _task_id(args, kwargs)
        started = time.monotonic()
        _emit(app, action="task.started", operation=operation, task_id=task_id, result="started")
        try:
            result = handler(*args, **kwargs)
            if inspect.isawaitable(result):
                async def await_result():
                    try:
                        awaited = await result
                        status = "succeeded"
                        if isinstance(awaited, dict) and (awaited.get("success") is False or str(awaited.get("status", "")).lower() in {"failed", "error"}):
                            status = "failed"
                        _emit(app, action="task." + status, operation=operation, task_id=task_id,
                              result=status, duration_ms=(time.monotonic() - started) * 1000)
                        return awaited
                    except asyncio.CancelledError:
                        _emit(app, action="task.cancelled", operation=operation, task_id=task_id,
                              result="cancelled", duration_ms=(time.monotonic() - started) * 1000)
                        raise
                    except Exception as exc:
                        _emit(app, action="task.failed", operation=operation, task_id=task_id,
                              result="failed", duration_ms=(time.monotonic() - started) * 1000,
                              error_code=type(exc).__name__)
                        raise
                return await_result()
            status = "succeeded"
            if isinstance(result, dict) and (result.get("success") is False or str(result.get("status", "")).lower() in {"failed", "error"}):
                status = "failed"
            _emit(app, action="task." + status, operation=operation, task_id=task_id,
                  result=status, duration_ms=(time.monotonic() - started) * 1000)
            return result
        except Exception as exc:
            _emit(app, action="task.failed", operation=operation, task_id=task_id,
                  result="failed", duration_ms=(time.monotonic() - started) * 1000,
                  error_code=type(exc).__name__)
            raise
    setattr(sync_wrapper, _MARKER, True)
    return sync_wrapper


def _wrap_value(value, app, operation):
    if callable(value):
        return _wrap_handler(value, app, operation)
    if isinstance(value, dict):
        return {key: _wrap_value(item, app, str(key)) for key, item in value.items()}
    return value


def install_task_audit_hooks(app) -> dict:
    """Wrap the existing DockerTaskManager.register handlers without changing its API."""
    try:
        from app.services.docker_tasks import DockerTaskManager
    except Exception:
        return {"installed": False, "reason": "docker_task_manager_import_failed"}
    original = getattr(DockerTaskManager, "register", None)
    if not callable(original):
        return {"installed": False, "reason": "register_method_unavailable"}
    if getattr(original, _MARKER, False):
        return {"installed": True, "already_installed": True}

    signature = None
    try:
        signature = inspect.signature(original)
    except (TypeError, ValueError):
        pass

    @functools.wraps(original)
    def register_wrapper(self, *args, **kwargs):
        operation = _operation(args, kwargs, original)
        wrapped_args = tuple(_wrap_value(value, app, operation) for value in args)
        wrapped_kwargs = {key: _wrap_value(value, app, operation) for key, value in kwargs.items()}
        return original(self, *wrapped_args, **wrapped_kwargs)

    setattr(register_wrapper, _MARKER, True)
    setattr(DockerTaskManager, "register", register_wrapper)
    return {"installed": True, "method": "DockerTaskManager.register", "signature": str(signature) if signature else "unknown"}
