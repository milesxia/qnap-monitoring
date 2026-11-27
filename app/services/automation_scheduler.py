from __future__ import annotations

import asyncio
import os
import uuid
import logging
from datetime import date, datetime, time as dt_time, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.config import settings
from app.storage.automation_schedule_db import AutomationScheduleError, AutomationScheduleStore


logger = logging.getLogger(__name__)


class AutomationSchedulerError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _utc_now() -> int:
    return int(datetime.now(timezone.utc).timestamp())


def _local_candidate(day: date, hhmm: str, zone: ZoneInfo) -> datetime:
    try:
        hour_text, minute_text = hhmm.split(":", 1)
        hour, minute = int(hour_text), int(minute_text)
    except (ValueError, AttributeError) as exc:
        raise AutomationSchedulerError("invalid_schedule_time", "Schedule time must use HH:MM", 422) from exc
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise AutomationSchedulerError("invalid_schedule_time", "Schedule time must use HH:MM", 422)
    candidate = datetime.combine(day, dt_time(hour, minute), tzinfo=zone)
    # Round-trip through UTC to reject a nonexistent local time during a DST jump.
    round_trip = candidate.astimezone(timezone.utc).astimezone(zone)
    if round_trip.date() != day or round_trip.hour != hour or round_trip.minute != minute:
        return round_trip
    return candidate


def next_occurrence(schedule: dict[str, Any], after_epoch: int) -> int:
    """Return the next local-calendar occurrence as a UTC epoch timestamp."""
    try:
        zone = ZoneInfo(str(schedule.get("timezone") or "UTC"))
    except ZoneInfoNotFoundError as exc:
        raise AutomationSchedulerError("invalid_timezone", "Timezone must be a valid IANA timezone", 422) from exc
    spec = schedule.get("schedule") if isinstance(schedule.get("schedule"), dict) else {}
    kind = schedule.get("schedule_type")
    now_local = datetime.fromtimestamp(after_epoch, timezone.utc).astimezone(zone)
    time_text = str(spec.get("time", "02:00"))

    if kind == "daily":
        for offset in range(0, 3):
            candidate = _local_candidate(now_local.date() + timedelta(days=offset), time_text, zone)
            if candidate.astimezone(timezone.utc).timestamp() > after_epoch:
                return int(candidate.astimezone(timezone.utc).timestamp())
        raise AutomationSchedulerError("schedule_calculation_failed", "Could not calculate next daily run", 422)

    if kind == "weekly":
        weekdays = spec.get("weekdays", [])
        if not isinstance(weekdays, list) or not weekdays or any(not isinstance(day, int) or day < 0 or day > 6 for day in weekdays):
            raise AutomationSchedulerError("invalid_weekdays", "Weekly schedules require weekdays from 0 to 6", 422)
        allowed = set(weekdays)
        for offset in range(0, 15):
            day = now_local.date() + timedelta(days=offset)
            if day.weekday() not in allowed:
                continue
            candidate = _local_candidate(day, time_text, zone)
            if candidate.astimezone(timezone.utc).timestamp() > after_epoch:
                return int(candidate.astimezone(timezone.utc).timestamp())
        raise AutomationSchedulerError("schedule_calculation_failed", "Could not calculate next weekly run", 422)

    if kind == "every_n_days":
        interval = spec.get("interval_days")
        if not isinstance(interval, int) or interval < 1 or interval > 365:
            raise AutomationSchedulerError("invalid_interval", "Every-N-days interval must be between 1 and 365", 422)
        try:
            anchor = date.fromisoformat(str(spec.get("anchor_date") or now_local.date().isoformat()))
        except ValueError as exc:
            raise AutomationSchedulerError("invalid_anchor_date", "Anchor date must use YYYY-MM-DD", 422) from exc
        delta = max(0, (now_local.date() - anchor).days)
        period = max(0, delta // interval)
        for offset in range(0, 3):
            day = anchor + timedelta(days=(period + offset) * interval)
            candidate = _local_candidate(day, time_text, zone)
            if candidate.astimezone(timezone.utc).timestamp() > after_epoch:
                return int(candidate.astimezone(timezone.utc).timestamp())
        raise AutomationSchedulerError("schedule_calculation_failed", "Could not calculate next interval run", 422)

    raise AutomationSchedulerError("invalid_schedule_type", "Supported schedule types are daily, weekly and every_n_days", 422)


class AutomationScheduler:
    """Single-instance, lease-protected scheduler that submits work to DockerTaskManager."""

    def __init__(self, store: AutomationScheduleStore, tasks: Any, engine: Any, *, poll_seconds: float = 15.0):
        self.store = store
        self.tasks = tasks
        self.engine = engine
        self.poll_seconds = max(5.0, min(float(poll_seconds), 60.0))
        self.owner_id = str(uuid.uuid4())
        self._stop = asyncio.Event()
        self._task: asyncio.Task | None = None

    @classmethod
    def from_app(cls, app: Any) -> "AutomationScheduler":
        config = getattr(app.state, "config", None)
        db_path = getattr(config, "app_db", settings.app_db)
        tasks = getattr(app.state, "docker_tasks", None)
        engine = getattr(app.state, "docker_engine", None)
        if tasks is None:
            raise AutomationSchedulerError("task_queue_unavailable", "Persistent task queue is not initialized", 503)
        try:
            poll = float(os.environ.get("QNAP_AUTOMATION_POLL_SECONDS", "15"))
        except (TypeError, ValueError):
            poll = 15.0
        return cls(AutomationScheduleStore(Path(db_path)), tasks, engine, poll_seconds=poll)

    async def start(self) -> None:
        if self._task is None or self._task.done():
            self.store.recover_interrupted_runs(120)
            self._stop.clear()
            self._task = asyncio.create_task(self._run_loop(), name="qnap-automation-scheduler")

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        self.store.release_lease(self.owner_id)

    async def _run_loop(self) -> None:
        while not self._stop.is_set():
            try:
                now = _utc_now()
                due = self.store.claim_due(
                    self.owner_id,
                    now,
                    45,
                    lambda item, current: next_occurrence(item, current),
                )
                for item in due:
                    if self._stop.is_set():
                        break
                    scheduled_for = int(item.get("scheduled_for", now))
                    if item.get("missed_policy") == "skip" and now - scheduled_for > 300:
                        self.store.finish_run(item["run_id"], "skipped_missed", detail={"reason": "missed_window"})
                        continue
                    await self._dispatch(item)
            except asyncio.CancelledError:
                raise
            except Exception:
                # Scheduler failures are isolated; the next poll retries other due work.
                logger.exception("Automation scheduler poll failed")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.poll_seconds)
            except asyncio.TimeoutError:
                pass
        self.store.release_lease(self.owner_id)

    def _inventory(self) -> list[dict[str, Any]]:
        if self.engine is None or not getattr(self.engine, "enabled", False):
            raise AutomationSchedulerError("docker_engine_unavailable", "Docker Engine is not connected", 503)
        if not getattr(self.engine, "mutations_enabled", False):
            raise AutomationSchedulerError("docker_mutations_disabled", "Scheduled restarts require Docker mutations to be enabled", 409)
        result = self.engine.list_containers(200)
        if not isinstance(result, dict) or result.get("truncated"):
            raise AutomationSchedulerError("container_inventory_incomplete", "Container inventory is incomplete; scheduled action was not started", 409)
        items = result.get("items")
        if not isinstance(items, list):
            raise AutomationSchedulerError("container_inventory_invalid", "Container inventory is unavailable", 503)
        return items

    @staticmethod
    def _container_map(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        for item in items:
            if not isinstance(item, dict):
                continue
            container_id = item.get("id") or item.get("container_id")
            if isinstance(container_id, str) and container_id:
                result[container_id] = item
        return result

    async def _sleep_with_lease(self, seconds: int) -> None:
        remaining = max(0, min(int(seconds), 60))
        while remaining > 0:
            if not self.store.renew_lease(self.owner_id, _utc_now(), 45):
                raise AutomationSchedulerError("scheduler_lease_lost", "Another scheduler instance acquired the lease", 409)
            step = min(5, remaining)
            await asyncio.sleep(step)
            remaining -= step

    async def _wait_ready(self, container_id: str, timeout: int) -> None:
        loop = asyncio.get_running_loop()
        started_at = loop.time()
        not_before = started_at + 5.0
        deadline = started_at + max(10, min(int(timeout), 180))
        while loop.time() < deadline:
            if not self.store.renew_lease(self.owner_id, _utc_now(), 45):
                raise AutomationSchedulerError("scheduler_lease_lost", "Another scheduler instance acquired the lease", 409)
            inventory = self._container_map(self._inventory())
            item = inventory.get(container_id)
            if item is None:
                raise AutomationSchedulerError("container_disappeared", "Container disappeared during scheduled restart", 409)
            state = str(item.get("state") or item.get("status") or "").lower()
            health = str(item.get("health") or "").lower()
            if state == "running" and health in {"", "healthy", "none", "not_configured"} and loop.time() >= not_before:
                return
            if health == "unhealthy":
                raise AutomationSchedulerError("container_unhealthy", "Container became unhealthy after scheduled restart", 409)
            await asyncio.sleep(2)
        raise AutomationSchedulerError("container_readiness_timeout", "Container did not become ready before the timeout", 504)

    async def _dispatch(self, schedule: dict[str, Any]) -> None:
        run_id = str(schedule["run_id"])
        target = schedule.get("target") if isinstance(schedule.get("target"), dict) else {}
        container_ids = target.get("container_ids")
        if target.get("kind") != "container_restart" or not isinstance(container_ids, list) or not container_ids:
            self.store.finish_run(run_id, "failed", error_code="unsupported_target", detail={"message": "Only container restart schedules are enabled in T06.1"})
            return
        if len(container_ids) > 10 or any(not isinstance(value, str) or len(value) < 12 or len(value) > 64 for value in container_ids):
            self.store.finish_run(run_id, "failed", error_code="invalid_target", detail={"message": "Schedule target must contain 1 to 10 valid container IDs"})
            return
        try:
            inventory = self._container_map(self._inventory())
            host_id = os.environ.get("HOSTNAME", "").strip().lower()
            management_name = os.environ.get("QNAP_MANAGEMENT_CONTAINER_NAME", "qnap-monitoring").strip().lstrip("/").casefold()
            for container_id in container_ids:
                item = inventory.get(container_id)
                if item is None:
                    raise AutomationSchedulerError("container_not_found", "A scheduled container is no longer present", 404)
                name = str(item.get("name") or "").lstrip("/").casefold()
                if name == management_name or (host_id and len(host_id) >= 8 and container_id.lower().startswith(host_id)):
                    raise AutomationSchedulerError("management_container_protected", "The QNAP Monitoring management container cannot be scheduled for restart", 403)
            task_ids: list[str] = []
            for index, container_id in enumerate(container_ids):
                if not self.store.renew_lease(self.owner_id, _utc_now(), 45):
                    raise AutomationSchedulerError("scheduler_lease_lost", "Another scheduler instance acquired the lease", 409)
                task = await self.tasks.enqueue(
                    "container.restart",
                    {"container_id": container_id, "timeout": 30, "schedule_id": schedule["schedule_id"], "schedule_run_id": run_id},
                    requested_by=None,
                )
                task_id = task.get("task_id") or task.get("id") if isinstance(task, dict) else None
                if isinstance(task_id, str):
                    task_ids.append(task_id)
                if not self.store.renew_lease(self.owner_id, _utc_now(), 45):
                    raise AutomationSchedulerError("scheduler_lease_lost", "Another scheduler instance acquired the lease", 409)
                await self._wait_ready(container_id, int(schedule.get("readiness_timeout_seconds", 120)))
                delay = int(schedule.get("readiness_delay_seconds", 0))
                if delay:
                    await self._sleep_with_lease(delay)
                stagger = int(schedule.get("stagger_seconds", 0))
                if index < len(container_ids) - 1 and stagger:
                    await self._sleep_with_lease(stagger)
            self.store.finish_run(run_id, "submitted", task_ids=task_ids, detail={"containers": len(container_ids)})
        except asyncio.CancelledError:
            self.store.finish_run(run_id, "interrupted", error_code="scheduler_stopped")
            raise
        except AutomationSchedulerError as exc:
            self.store.finish_run(run_id, "failed", error_code=exc.code, detail={"message": exc.message})
        except Exception:
            self.store.finish_run(run_id, "failed", error_code="task_submission_failed", detail={"message": "Scheduled operation could not be submitted"})


    def validate_definition(self, data: dict[str, Any], *, existing: dict[str, Any] | None = None) -> dict[str, Any]:
        current = existing or {}
        merged = {
            "name": str(data.get("name", current.get("name", ""))).strip(),
            "schedule_type": data.get("schedule_type", current.get("schedule_type", "daily")),
            "schedule": data.get("schedule", current.get("schedule", {"time": "02:00"})),
            "timezone": data.get("timezone", current.get("timezone", "UTC")),
            "target": data.get("target", current.get("target", {})),
            "enabled": bool(data.get("enabled", current.get("enabled", True))),
            "missed_policy": data.get("missed_policy", current.get("missed_policy", "skip")),
            "stagger_seconds": int(data.get("stagger_seconds", current.get("stagger_seconds", 0))),
            "readiness_delay_seconds": int(data.get("readiness_delay_seconds", current.get("readiness_delay_seconds", 0))),
            "readiness_timeout_seconds": int(data.get("readiness_timeout_seconds", current.get("readiness_timeout_seconds", 120))),
        }
        if not merged["name"] or len(merged["name"]) > 80:
            raise AutomationSchedulerError("invalid_schedule_name", "Schedule name must contain 1 to 80 characters", 422)
        if merged["schedule_type"] not in {"daily", "weekly", "every_n_days"}:
            raise AutomationSchedulerError("invalid_schedule_type", "Supported schedule types are daily, weekly and every_n_days", 422)
        if merged["missed_policy"] not in {"skip", "run_once"}:
            raise AutomationSchedulerError("invalid_missed_policy", "Missed policy must be skip or run_once", 422)
        for key, maximum in (("stagger_seconds", 60), ("readiness_delay_seconds", 60)):
            if merged[key] < 0 or merged[key] > maximum:
                raise AutomationSchedulerError("invalid_schedule_delay", f"{key} must be between 0 and {maximum}", 422)
        if merged["readiness_timeout_seconds"] < 10 or merged["readiness_timeout_seconds"] > 180:
            raise AutomationSchedulerError("invalid_readiness_timeout", "Readiness timeout must be between 10 and 180 seconds", 422)
        try:
            ZoneInfo(str(merged["timezone"]))
        except ZoneInfoNotFoundError as exc:
            raise AutomationSchedulerError("invalid_timezone", "Timezone must be a valid IANA timezone", 422) from exc
        if not isinstance(merged["schedule"], dict):
            raise AutomationSchedulerError("invalid_schedule", "Schedule definition must be an object", 422)
        allowed_schedule_fields = {
            "daily": {"time"},
            "weekly": {"time", "weekdays"},
            "every_n_days": {"time", "interval_days", "anchor_date"},
        }[merged["schedule_type"]]
        if set(merged["schedule"]) - allowed_schedule_fields:
            raise AutomationSchedulerError("unknown_schedule_fields", "Schedule contains unsupported fields", 422)
        if not isinstance(merged["target"], dict) or merged["target"].get("kind") != "container_restart":
            raise AutomationSchedulerError("invalid_schedule_target", "T06.1 supports scheduled container restarts", 422)
        if set(merged["target"]) - {"kind", "container_ids"}:
            raise AutomationSchedulerError("unknown_target_fields", "Schedule target contains unsupported fields", 422)
        ids = merged["target"].get("container_ids")
        if not isinstance(ids, list) or not 1 <= len(ids) <= 10:
            raise AutomationSchedulerError("invalid_schedule_targets", "Select between 1 and 10 unique containers", 422)
        if any(not isinstance(value, str) or len(value) < 12 or len(value) > 64 for value in ids):
            raise AutomationSchedulerError("invalid_container_id", "A container ID is invalid", 422)
        if len(set(ids)) != len(ids):
            raise AutomationSchedulerError("duplicate_container_target", "A container can only appear once in a schedule", 422)
        needs_live_validation = existing is None or "target" in data or data.get("enabled") is True
        if merged["enabled"] and needs_live_validation:
            inventory = self._container_map(self._inventory())
            management_name = os.environ.get("QNAP_MANAGEMENT_CONTAINER_NAME", "qnap-monitoring").strip().lstrip("/").casefold()
            host_id = os.environ.get("HOSTNAME", "").strip().lower()
            resolved_ids = []
            for requested_id in ids:
                matches = [full_id for full_id in inventory if full_id.startswith(requested_id) or requested_id.startswith(full_id)]
                if len(matches) != 1:
                    code = "container_not_found" if not matches else "ambiguous_container_id"
                    message = "A selected container is not present in the current Docker inventory" if not matches else "A selected container ID prefix is ambiguous"
                    raise AutomationSchedulerError(code, message, 404 if not matches else 409)
                container_id = matches[0]
                item = inventory[container_id]
                name = str(item.get("name") or "").lstrip("/").casefold()
                if name == management_name or (host_id and len(host_id) >= 8 and container_id.lower().startswith(host_id)):
                    raise AutomationSchedulerError("management_container_protected", "The QNAP Monitoring management container cannot be scheduled for restart", 403)
                resolved_ids.append(container_id)
            merged["target"] = {"kind": "container_restart", "container_ids": resolved_ids}
        merged["next_run_at"] = next_occurrence(merged, _utc_now())
        return merged

    def create_schedule(self, data: dict[str, Any]) -> dict[str, Any]:
        return self.store.create(self.validate_definition(data))

    def update_schedule(self, schedule_id: str, data: dict[str, Any]) -> dict[str, Any]:
        current = self.store.get(schedule_id)
        if current is None:
            raise AutomationSchedulerError("schedule_not_found", "Schedule was not found", 404)
        return self.store.update(schedule_id, self.validate_definition(data, existing=current))
