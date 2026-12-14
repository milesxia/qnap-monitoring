from __future__ import annotations

import asyncio
import logging
from contextlib import closing
import json
import math
import re
import sqlite3
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

TaskHandler = Callable[[dict[str, Any], Callable[[dict[str, Any]], Awaitable[None]]], Awaitable[dict[str, Any] | None]]
_TASK_TYPE_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,79}$")
_EVENT_TYPE_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_.-]{0,79}$")
_SENSITIVE_PARTS = (
    "password", "passwd", "token", "secret", "authorization", "private_key",
    "api_key", "apikey", "credential", "client_secret", "access_key",
)
_TEXT_SECRET_RE = re.compile(
    r"(?i)(\b(?:password|passwd|(?:access|refresh|id)[_-]?token|token|secret|"
    r"api[_-]?key|private[_-]?key|client[_-]?secret|authorization|credential)\b\s*[:=]\s*)([^\s,;]+)"
)
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*")
_URL_CREDENTIAL_RE = re.compile(r"(https?://)[^/@\s:]+:[^/@\s]+@")
_MAX_JSON_BYTES = 65536
_MAX_EVENT_BYTES = 16384


def _safe_text(value: str, limit: int = 2000) -> str:
    value = _TEXT_SECRET_RE.sub(r"\1[REDACTED]", value)
    value = _BEARER_RE.sub("Bearer [REDACTED]", value)
    value = _URL_CREDENTIAL_RE.sub(r"\1[REDACTED]@", value)
    return value[:limit]


def _safe_payload(value: Any, depth: int = 0) -> Any:
    """Bound and redact JSON-like values before persistence or event publication."""
    if depth > 8:
        return "[MAX_DEPTH]"
    if isinstance(value, dict):
        safe: dict[str, Any] = {}
        for index, (key, item) in enumerate(value.items()):
            if index >= 500:
                safe["_truncated"] = True
                break
            key_text = str(key).lower().replace("-", "_")
            safe_key = str(key)[:128]
            safe[safe_key] = "[REDACTED]" if any(part in key_text for part in _SENSITIVE_PARTS) else _safe_payload(item, depth + 1)
        return safe
    if isinstance(value, (list, tuple)):
        safe = [_safe_payload(item, depth + 1) for item in value[:500]]
        if len(value) > 500:
            safe.append("[TRUNCATED]")
        return safe
    if isinstance(value, str):
        return _safe_text(value, 16384)
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (int, bool)) or value is None:
        return value
    return _safe_text(str(value), 1024)


def _encode_payload(value: Any, maximum: int = _MAX_JSON_BYTES) -> str:
    safe = _safe_payload(value)
    encoded = json.dumps(safe, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    if len(encoded.encode("utf-8")) > maximum:
        raise ValueError(f"payload exceeds {maximum} bytes after redaction")
    return encoded


class TaskStore:
    """Persistent task repository using the additive table created by T02.1."""

    def __init__(self, database_path: Path):
        self.path = Path(database_path)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=10000")
        return conn

    @staticmethod
    def _decode(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        item = dict(row)
        for source, target in (("request_json", "request"), ("result_json", "result")):
            raw = item.pop(source, "{}")
            try:
                parsed = json.loads(raw or "{}")
            except (TypeError, json.JSONDecodeError):
                parsed = {}
            item[target] = _safe_payload(parsed)
        item["error_message"] = _safe_text(str(item.get("error_message", "")))
        item["id"] = int(item["id"])
        item["node_id"] = int(item["node_id"]) if item["node_id"] is not None else None
        item["requested_by"] = int(item["requested_by"]) if item["requested_by"] is not None else None
        return item

    def enqueue(self, task_type: str, request: dict[str, Any], requested_by: int | None, node_id: int | None) -> dict[str, Any]:
        task_type = task_type.strip()
        if not _TASK_TYPE_RE.fullmatch(task_type):
            raise ValueError("task_type must start with a lowercase letter and contain only a-z, 0-9, dot, underscore or hyphen (max 80)")
        if not isinstance(request, dict):
            raise ValueError("task request must be an object")
        if requested_by is not None and (not isinstance(requested_by, int) or requested_by < 1):
            raise ValueError("requested_by must be a positive integer or null")
        if node_id is not None and (not isinstance(node_id, int) or node_id < 1):
            raise ValueError("node_id must be a positive integer or null")
        payload = _encode_payload(request)
        now = int(time.time())
        with closing(self._connect()) as conn:
            cursor = conn.execute(
                "INSERT INTO v11_docker_tasks(node_id,task_type,status,request_json,result_json,error_message,requested_by,created_at) VALUES(?,?,'queued',?,'{}','',?,?)",
                (node_id, task_type, payload, requested_by, now),
            )
            task_id = int(cursor.lastrowid)
            conn.commit()
            row = conn.execute("SELECT * FROM v11_docker_tasks WHERE id=?", (task_id,)).fetchone()
        decoded = self._decode(row)
        assert decoded is not None
        return decoded

    def get(self, task_id: int) -> dict[str, Any] | None:
        with closing(self._connect()) as conn:
            return self._decode(conn.execute("SELECT * FROM v11_docker_tasks WHERE id=?", (task_id,)).fetchone())

    def list(self, limit: int = 50, status: str | None = None) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 100))
        allowed = {"queued", "running", "succeeded", "failed", "cancelled"}
        if status is not None and status not in allowed:
            raise ValueError("invalid task status")
        with closing(self._connect()) as conn:
            if status:
                rows = conn.execute("SELECT * FROM v11_docker_tasks WHERE status=? ORDER BY id DESC LIMIT ?", (status, limit)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM v11_docker_tasks ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [item for row in rows if (item := self._decode(row)) is not None]

    def recover_interrupted(self) -> int:
        """Mark tasks left running by an unclean process exit as failed."""
        with closing(self._connect()) as conn:
            cursor = conn.execute(
                "UPDATE v11_docker_tasks SET status='failed',error_message='Worker restarted; previous execution outcome is unknown',finished_at=? WHERE status='running'",
                (int(time.time()),),
            )
            conn.commit()
            return int(cursor.rowcount)

    def claim_next(self, task_types: tuple[str, ...]) -> dict[str, Any] | None:
        if not task_types:
            return None
        placeholders = ",".join("?" for _ in task_types)
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                f"SELECT id FROM v11_docker_tasks WHERE status='queued' AND task_type IN ({placeholders}) ORDER BY id ASC LIMIT 1",
                task_types,
            ).fetchone()
            if row is None:
                conn.commit()
                return None
            task_id = int(row[0])
            now = int(time.time())
            changed = conn.execute("UPDATE v11_docker_tasks SET status='running',started_at=? WHERE id=? AND status='queued'", (now, task_id)).rowcount
            if changed != 1:
                conn.rollback()
                return None
            claimed = conn.execute("SELECT * FROM v11_docker_tasks WHERE id=?", (task_id,)).fetchone()
            conn.commit()
        return self._decode(claimed)

    def finish(self, task_id: int, status: str, result: dict[str, Any] | None = None, error: str = "") -> dict[str, Any] | None:
        if status not in {"succeeded", "failed", "cancelled"}:
            raise ValueError("invalid terminal task status")
        if result is not None and not isinstance(result, dict):
            raise ValueError("task result must be an object")
        result_json = _encode_payload(result or {})
        with closing(self._connect()) as conn:
            conn.execute(
                "UPDATE v11_docker_tasks SET status=?,result_json=?,error_message=?,finished_at=? WHERE id=? AND status IN ('queued','running')",
                (status, result_json, _safe_text(str(error)), int(time.time()), task_id),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM v11_docker_tasks WHERE id=?", (task_id,)).fetchone()
        return self._decode(row)

    def cancel_queued(self, task_id: int) -> dict[str, Any] | None:
        with closing(self._connect()) as conn:
            conn.execute(
                "UPDATE v11_docker_tasks SET status='cancelled',error_message='Cancelled before execution',finished_at=? WHERE id=? AND status='queued'",
                (int(time.time()), task_id),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM v11_docker_tasks WHERE id=?", (task_id,)).fetchone()
        return self._decode(row)


class EventBus:
    """Bounded in-process event fan-out; slow subscribers cannot block workers."""

    def __init__(self, queue_size: int = 100):
        self.queue_size = max(10, min(int(queue_size), 1000))
        self._subscribers: set[asyncio.Queue] = set()
        self._lock = asyncio.Lock()

    async def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=self.queue_size)
        async with self._lock:
            self._subscribers.add(queue)
        return queue

    async def unsubscribe(self, queue: asyncio.Queue) -> None:
        async with self._lock:
            self._subscribers.discard(queue)

    async def publish(self, event_type: str, payload: dict[str, Any]) -> None:
        if not _EVENT_TYPE_RE.fullmatch(event_type):
            raise ValueError("invalid event type")
        if not isinstance(payload, dict):
            raise ValueError("event payload must be an object")
        safe_payload = _safe_payload(payload)
        encoded_size = len(json.dumps(safe_payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8"))
        if encoded_size > _MAX_EVENT_BYTES:
            safe_payload = {"truncated": True, "reason": "event payload exceeded size limit"}
        event = {"type": event_type, "timestamp": int(time.time()), "data": safe_payload}
        async with self._lock:
            subscribers = tuple(self._subscribers)
        for queue in subscribers:
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                pass


class DockerTaskManager:
    """Single-worker persistent task queue. Handlers are registered by later modules."""

    def __init__(self, database_path: Path, poll_interval: float = 0.5):
        self.store = TaskStore(database_path)
        self.events = EventBus()
        self.poll_interval = max(0.1, min(float(poll_interval), 5.0))
        self._handlers: dict[str, TaskHandler] = {}
        self._worker: asyncio.Task | None = None
        self._stopping = False

    @property
    def running(self) -> bool:
        return self._worker is not None and not self._worker.done()

    def register_handler(self, task_type: str, handler: TaskHandler) -> None:
        if not _TASK_TYPE_RE.fullmatch(task_type or "") or not callable(handler):
            raise ValueError("invalid task type or handler")
        if task_type in self._handlers:
            raise ValueError(f"handler already registered: {task_type}")
        self._handlers[task_type] = handler

    async def enqueue(self, task_type: str, request: dict[str, Any], requested_by: int | None = None, node_id: int | None = None) -> dict[str, Any]:
        task = await asyncio.to_thread(self.store.enqueue, task_type, request, requested_by, node_id)
        await self.events.publish("task.queued", {"task": task})
        return task

    def get_task(self, task_id: int) -> dict[str, Any] | None:
        return self.store.get(task_id)

    def list_tasks(self, limit: int = 50, status: str | None = None) -> list[dict[str, Any]]:
        return self.store.list(limit, status)

    async def cancel(self, task_id: int) -> dict[str, Any] | None:
        task = await asyncio.to_thread(self.store.cancel_queued, task_id)
        if task and task["status"] == "cancelled":
            await self.events.publish("task.cancelled", {"task": task})
        return task

    async def start(self) -> None:
        if self.running:
            return
        await asyncio.to_thread(self.store.recover_interrupted)
        self._stopping = False
        self._worker = asyncio.create_task(self._run(), name="v11-docker-task-worker")

    async def stop(self) -> None:
        self._stopping = True
        worker = self._worker
        if worker and not worker.done():
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
        self._worker = None

    async def _run(self) -> None:
        while not self._stopping:
            try:
                task = await asyncio.to_thread(self.store.claim_next, tuple(self._handlers))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                await self.events.publish("task.worker_error", {"message": str(exc)})
                await asyncio.sleep(min(5.0, max(1.0, self.poll_interval * 4)))
                continue
            if task is None:
                await asyncio.sleep(self.poll_interval)
                continue
            task_id = task["id"]
            await self.events.publish("task.started", {"task": task})
            handler = self._handlers[task["task_type"]]

            async def progress(data: dict[str, Any]) -> None:
                await self.events.publish("task.progress", {"task_id": task_id, "progress": data})

            task_log = logging.getLogger("qnap.compose" if str(task["task_type"]).startswith("compose.") else "qnap.docker")
            try:
                result = await handler(task["request"], progress)
                completed = await asyncio.to_thread(self.store.finish, task_id, "succeeded", result or {})
                await self.events.publish("task.succeeded", {"task": completed or {"id": task_id}})
                task_log.info("%s finished (task %s)", task["task_type"], str(task_id)[:12])
            except asyncio.CancelledError:
                failed = await asyncio.to_thread(self.store.finish, task_id, "failed", {}, "Worker stopped while task was running")
                await self.events.publish("task.failed", {"task": failed or {"id": task_id}, "reason": "worker_stopped"})
                raise
            except Exception as exc:
                failed = await asyncio.to_thread(self.store.finish, task_id, "failed", {}, str(exc))
                await self.events.publish("task.failed", {"task": failed or {"id": task_id}})
                task_log.warning("%s failed (task %s): %s", task["task_type"], str(task_id)[:12], exc)
