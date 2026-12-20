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
        _poke_bots(request)
        return {"channel_id": channel_id, "secret_saved": True}
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@router.put("/channels/{channel_id}")
def update_channel(channel_id: str, body: ChannelInput, request: Request, user=Depends(require_role("admin"))):
    try:
        channel_id = manager(request).save_channel(body.kind, body.name, body.config, body.enabled, channel_id)
        _poke_bots(request)
        return {"channel_id": channel_id, "secret_saved": True}
    except ValueError as exc:
        raise HTTPException(404 if str(exc) == "channel_not_found" else 422, str(exc))


@router.delete("/channels/{channel_id}")
def delete_channel(channel_id: str, request: Request, user=Depends(require_role("admin"))):
    manager(request).store.delete_channel(channel_id)
    _poke_bots(request)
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


# ---- chat control: Telegram polling status and the WeCom app callback ----

def _poke_bots(request: Request) -> None:
    bots = getattr(request.app.state, "telegram_bots", None)
    if bots is not None:
        bots.poke()

def _chat_control(request: Request):
    control = getattr(request.app.state, "chat_control", None)
    if control is None:
        from app.services.chat_control import ChatControl
        control = request.app.state.chat_control = ChatControl(request.app)
    return control


@router.get("/interactive-status")
def interactive_status(request: Request, user=Depends(require_role("admin"))):
    """Whether each Telegram channel with buttons is listening, and why not."""
    bots = getattr(request.app.state, "telegram_bots", None)
    service = getattr(request.app.state, "notification_manager", None)
    guard = getattr(service, "loop_guard", None)
    return {"telegram": dict(bots.status) if bots is not None else {},
            "sender": guard.status() if guard is not None else {"failures": 0, "last_error": "", "last_error_at": 0}}


def _wecom_channel(request: Request, channel_id: str):
    from app.services.wecom_app import WeComCrypto, WeComError
    svc = manager(request)
    row = next((item for item in svc.store.list_channels() if item["channel_id"] == channel_id), None)
    if row is None or row["kind"] != "wecom_app" or not row["enabled"]:
        raise HTTPException(404, "not_found")
    try:
        config = svc.decrypt(svc.store.channel_secret(channel_id) or "")
        if not config.get("token") or not config.get("encoding_aes_key"):
            raise HTTPException(404, "not_found")
        return config, WeComCrypto(config["token"], config["encoding_aes_key"], config["corp_id"])
    except (RuntimeError, WeComError):
        raise HTTPException(404, "not_found") from None


def _fresh(timestamp: str) -> bool:
    import time
    try:
        return abs(time.time() - int(timestamp)) <= 600
    except (TypeError, ValueError):
        return False


@router.get("/wecom/{channel_id}/callback")
def wecom_verify(channel_id: str, request: Request, msg_signature: str = "", timestamp: str = "", nonce: str = "", echostr: str = ""):
    """WeCom checks the callback address by asking for the decrypted echostr."""
    from fastapi.responses import PlainTextResponse
    from app.services.wecom_app import WeComError
    config, crypto = _wecom_channel(request, channel_id)
    try:
        crypto.verify(msg_signature, timestamp, nonce, echostr)
        return PlainTextResponse(crypto.decrypt(echostr))
    except WeComError:
        raise HTTPException(403, "forbidden") from None


@router.post("/wecom/{channel_id}/callback")
async def wecom_message(channel_id: str, request: Request, msg_signature: str = "", timestamp: str = "", nonce: str = ""):
    """A member's message to the app: answered in the reply, or by a message once a slow action finishes."""
    import asyncio
    from fastapi.responses import PlainTextResponse, Response
    from app.services.wecom_app import MAX_BODY, ReplayGuard, WeComError, send_text, tag
    config, crypto = _wecom_channel(request, channel_id)
    body = await request.body()
    if len(body) > MAX_BODY or not _fresh(timestamp):
        raise HTTPException(403, "forbidden")
    encrypted = tag(body.decode("utf-8", "replace"), "Encrypt") or ""
    try:
        crypto.verify(msg_signature, timestamp, nonce, encrypted)
        inner = crypto.decrypt(encrypted)
    except WeComError:
        raise HTTPException(403, "forbidden") from None
    guard = getattr(request.app.state, "wecom_replay_guard", None) or ReplayGuard()
    request.app.state.wecom_replay_guard = guard
    sender = tag(inner, "FromUserName") or ""
    if not guard.first_time(tag(inner, "MsgId") or f"{sender}:{tag(inner, 'CreateTime')}:{nonce}"):
        return PlainTextResponse("success")
    allowed = config.get("allowed_users") or []
    if tag(inner, "MsgType") != "text" or not sender or (allowed and sender not in allowed):
        return PlainTextResponse("success")
    control = _chat_control(request)
    task = asyncio.ensure_future(control.handle_text(tag(inner, "Content") or "", f"wecom:{channel_id}:{sender}",
                                                     f"wecom:{sender}", bool(config.get("allow_actions"))))
    try:
        # WeCom waits five seconds for an answer and then retries.
        reply = await asyncio.wait_for(asyncio.shield(task), timeout=4.0)
    except asyncio.TimeoutError:
        async def finish():
            try:
                result = await task
                await asyncio.to_thread(send_text, config, result.text, sender)
            except Exception:
                pass
        asyncio.ensure_future(finish())
        reply_text = "正在处理，完成后会发消息给你。"
    else:
        reply_text = reply.text
    xml = crypto.reply(reply_text, sender, tag(inner, "ToUserName") or config["corp_id"], nonce)
    return Response(content=xml, media_type="application/xml")


def install_chat_control(app) -> None:
    """Start listening on Telegram channels that have buttons and commands turned on."""
    from contextlib import asynccontextmanager
    from app.services.telegram_bot import TelegramBots

    previous = app.router.lifespan_context

    def notifications():
        value = getattr(app.state, "notification_manager", None)
        if value is None:
            value = app.state.notification_manager = NotificationManager(settings.app_db, settings.data_dir)
        return value

    @asynccontextmanager
    async def lifespan(application):
        async with previous(application):
            bots = TelegramBots(application, notifications)
            application.state.telegram_bots = bots
            try:
                notifications().ensure_worker()
            except Exception:
                pass
            bots.start()
            try:
                yield
            finally:
                await bots.stop()

    app.router.lifespan_context = lifespan
