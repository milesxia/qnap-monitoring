from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.auth.dependencies import current_user, require_role
from app.services.automation_scheduler import AutomationScheduler, AutomationSchedulerError
from app.storage.automation_schedule_db import AutomationScheduleError


router = APIRouter(prefix="/api/automation", tags=["automation-scheduler"])


class ScheduleBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    schedule_type: str = Field(pattern="^(daily|weekly|every_n_days)$")
    schedule: dict[str, Any]
    timezone: str = Field(default="UTC", min_length=1, max_length=64)
    target: dict[str, Any]
    enabled: bool = True
    missed_policy: str = Field(default="skip", pattern="^(skip|run_once)$")
    stagger_seconds: int = Field(default=0, ge=0, le=60)
    readiness_delay_seconds: int = Field(default=0, ge=0, le=60)
    readiness_timeout_seconds: int = Field(default=120, ge=10, le=180)


class SchedulePatchBody(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    schedule_type: str | None = Field(default=None, pattern="^(daily|weekly|every_n_days)$")
    schedule: dict[str, Any] | None = None
    timezone: str | None = Field(default=None, min_length=1, max_length=64)
    target: dict[str, Any] | None = None
    enabled: bool | None = None
    missed_policy: str | None = Field(default=None, pattern="^(skip|run_once)$")
    stagger_seconds: int | None = Field(default=None, ge=0, le=60)
    readiness_delay_seconds: int | None = Field(default=None, ge=0, le=60)
    readiness_timeout_seconds: int | None = Field(default=None, ge=10, le=180)


def _scheduler(request: Request) -> AutomationScheduler:
    service = getattr(request.app.state, "automation_scheduler", None)
    if service is None:
        raise HTTPException(status_code=503, detail={"code": "automation_scheduler_unavailable", "message": "Automation scheduler is not initialized"})
    return service


def _call(method, *args, **kwargs):
    try:
        return method(*args, **kwargs)
    except (AutomationSchedulerError, AutomationScheduleError) as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc


def _values(body: BaseModel, *, exclude_unset: bool = True, exclude_none: bool = False) -> dict[str, Any]:
    if hasattr(body, "model_dump"):
        return body.model_dump(exclude_unset=exclude_unset, exclude_none=exclude_none)
    return body.dict(exclude_unset=exclude_unset, exclude_none=exclude_none)


def _audit(request: Request, user: dict, action: str, detail: dict[str, Any]) -> None:
    app_db = getattr(request.app.state, "app_db", None)
    if app_db is not None and hasattr(app_db, "audit"):
        try:
            app_db.audit(user, action, detail)
        except Exception:
            pass


@router.get("/schedules")
def list_schedules(request: Request, include_disabled: bool = Query(default=True), user=Depends(current_user)):
    return {"schedules": _call(_scheduler(request).store.list, include_disabled)}


@router.post("/schedules", status_code=201)
def create_schedule(body: ScheduleBody, request: Request, user=Depends(require_role("admin"))):
    schedule = _call(_scheduler(request).create_schedule, _values(body, exclude_unset=False))
    _audit(request, user, "automation.schedule.create", {"schedule_id": schedule["schedule_id"], "schedule_type": schedule["schedule_type"]})
    return {"schedule": schedule}


@router.patch("/schedules/{schedule_id}")
def update_schedule(schedule_id: str, body: SchedulePatchBody, request: Request, user=Depends(require_role("admin"))):
    schedule = _call(_scheduler(request).update_schedule, schedule_id, _values(body, exclude_none=True))
    _audit(request, user, "automation.schedule.update", {"schedule_id": schedule_id})
    return {"schedule": schedule}


@router.delete("/schedules/{schedule_id}")
def delete_schedule(schedule_id: str, request: Request, user=Depends(require_role("admin"))):
    deleted = _call(_scheduler(request).store.delete, schedule_id)
    if not deleted:
        raise HTTPException(status_code=404, detail={"code": "schedule_not_found", "message": "Schedule was not found"})
    _audit(request, user, "automation.schedule.delete", {"schedule_id": schedule_id})
    return {"deleted": True, "schedule_id": schedule_id}



@router.get("/schedules/{schedule_id}/runs")
def schedule_history(schedule_id: str, request: Request, limit: int = Query(default=50, ge=1, le=200), user=Depends(require_role("operator"))):
    if _scheduler(request).store.get(schedule_id) is None:
        raise HTTPException(status_code=404, detail={"code": "schedule_not_found", "message": "Schedule was not found"})
    return {"runs": _scheduler(request).store.history(schedule_id, limit)}
