from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.auth.dependencies import require_role
from app.config import settings
from app.services.notification_manager import EVENT_LABELS, EVENT_TYPES, NotificationManager

router = APIRouter(prefix="/api/notifications", tags=["notifications"])


def manager(request: Request) -> NotificationManager:
    value = getattr(request.app.state, "notification_manager", None)
    if value is None:
        value = NotificationManager(settings.app_db, settings.data_dir)
        request.app.state.notification_manager = value
    value.ensure_worker()
    return value


class ChannelInput(BaseModel):
    kind: str
    name: str = Field(min_length=1, max_length=80)
    config: dict
    enabled: bool = True


class RuleInput(BaseModel):
    event_type: str
    channel_ids: list[str] = Field(default_factory=list)
    enabled: bool = True
    cooldown_seconds: int = Field(default=300, ge=0, le=86400)
    quiet_start: str | None = None
    quiet_end: str | None = None
    timezone: str = "Asia/Shanghai"


class EventInput(BaseModel):
    event_type: str
    payload: dict = Field(default_factory=dict)


@router.get("/channels")
def list_channels(request: Request, user=Depends(require_role("viewer"))):
    svc = manager(request)
    # Recipients and hosts are only shown to admins; secrets are never returned.
    return {"items": svc.describe_channels() if user.get("role") == "admin" else svc.store.list_channels()}


@router.post("/channels")
def save_channel(body: ChannelInput, request: Request, user=Depends(require_role("admin"))):
    try:
        channel_id = manager(request).save_channel(body.kind, body.name, body.config, body.enabled)
        return {"channel_id": channel_id, "secret_saved": True}
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@router.put("/channels/{channel_id}")
def update_channel(channel_id: str, body: ChannelInput, request: Request, user=Depends(require_role("admin"))):
    try:
        channel_id = manager(request).save_channel(body.kind, body.name, body.config, body.enabled, channel_id)
        return {"channel_id": channel_id, "secret_saved": True}
    except ValueError as exc:
        raise HTTPException(404 if str(exc) == "channel_not_found" else 422, str(exc))


@router.delete("/channels/{channel_id}")
def delete_channel(channel_id: str, request: Request, user=Depends(require_role("admin"))):
    manager(request).store.delete_channel(channel_id)
    return {"ok": True}


@router.post("/channels/{channel_id}/test")
async def test_channel(channel_id: str, request: Request, user=Depends(require_role("admin"))):
    try:
        return await manager(request).test_channel(channel_id)
    except ValueError as exc:
        raise HTTPException(404 if str(exc) == "channel_not_found" else 422, str(exc))
    except Exception as exc:
        raise HTTPException(502, getattr(exc, "code", None) or "notification_test_failed")


@router.get("/rules")
def list_rules(request: Request, user=Depends(require_role("viewer"))):
    return {"event_types": sorted(EVENT_TYPES), "event_labels": EVENT_LABELS, "items": manager(request).store.list_rules()}


@router.put("/rules")
def replace_rules(body: list[RuleInput], request: Request, user=Depends(require_role("admin"))):
    try:
        items = [x.model_dump() for x in body]
        if any(x["event_type"] not in EVENT_TYPES for x in items):
            raise ValueError("unsupported_event_type")
        manager(request).store.replace_rules(items)
        return {"ok": True, "items": manager(request).store.list_rules()}
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@router.post("/events")
async def emit_event(body: EventInput, background: BackgroundTasks, request: Request, user=Depends(require_role("operator"))):
    try:
        svc = manager(request)
        event_id = await svc.emit(body.event_type, body.payload)
        background.add_task(svc.dispatch_pending, 20)
        return {"event_id": event_id, "queued": True}
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@router.get("/deliveries")
def deliveries(request: Request, limit: int = 100, user=Depends(require_role("viewer"))):
    return {"items": manager(request).store.deliveries(limit)}


@router.post("/dispatch")
async def dispatch(request: Request, user=Depends(require_role("admin"))):
    return {"items": await manager(request).dispatch_pending(100)}
