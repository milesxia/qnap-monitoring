"""Telegram buttons and commands: long-polls getUpdates for every Telegram
channel with interaction turned on, so it works behind NAT without a public
webhook. Messages from chats that are not allowed are ignored."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import socket
import time
import urllib.error
import urllib.request
from typing import Any

from app.services import host_network
from app.services.chat_control import ChatControl, Reply

LOG = logging.getLogger("qnap.notify.telegram")
DEFAULT_API = "https://api.telegram.org"
POLL_SECONDS = 25
RECONCILE_SECONDS = 30


class TelegramError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def call(config: dict[str, Any], method: str, body: dict[str, Any], timeout: float = 10) -> Any:
    from app.services import outbound_proxy
    base = (config.get("api_base") or DEFAULT_API).rstrip("/")
    opener = urllib.request.build_opener(outbound_proxy.handler("telegram"), *host_network.handlers())
    request = urllib.request.Request(f"{base}/bot{config['bot_token']}/{method}", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read(2_000_000)
    except urllib.error.HTTPError as exc:
        raise TelegramError({401: "unauthorized", 404: "unauthorized", 409: "conflict"}.get(exc.code, f"http_{exc.code}")) from None
    except (TimeoutError, socket.timeout):
        raise TelegramError("timeout") from None
    except urllib.error.URLError:
        raise TelegramError("network_error") from None
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        raise TelegramError("invalid_response") from None
    if not data.get("ok"):
        raise TelegramError("rejected")
    return data.get("result")


def keyboard(reply: Reply) -> dict[str, Any] | None:
    rows = [[{"text": label[:40], "callback_data": data} for label, data in row if len(data.encode()) <= 64] for row in reply.buttons]
    rows = [row for row in rows if row]
    return {"inline_keyboard": rows} if rows else None


def allowed_chats(config: dict[str, Any]) -> set[str]:
    chats = {str(item) for item in config.get("allowed_chat_ids") or []}
    if not chats and str(config.get("chat_id", "")).lstrip("-").isdigit():
        chats.add(str(config["chat_id"]))
    return chats


class TelegramBots:
    def __init__(self, app: Any, notifications_getter):
        self.app = app
        self.control = ChatControl(app)
        self._notifications = notifications_getter
        self._tasks: dict[str, tuple[str, asyncio.Task]] = {}
        self.status: dict[str, dict[str, Any]] = {}
        self._runner: asyncio.Task | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._changed: asyncio.Event | None = None
        self._call = call

    def _wanted(self) -> dict[str, dict[str, Any]]:
        manager = self._notifications()
        if manager is None:
            return {}
        wanted = {}
        for row in manager.store.list_channels():
            if row.get("kind") != "telegram" or not row.get("enabled"):
                continue
            try:
                config = manager.decrypt(manager.store.channel_secret(row["channel_id"]) or "")
            except RuntimeError:
                continue
            if config.get("interactive"):
                wanted[row["channel_id"]] = config
        return wanted

    def reconcile(self) -> None:
        wanted = self._wanted()
        for channel_id, (digest, task) in list(self._tasks.items()):
            config = wanted.get(channel_id)
            if config is None or _digest(config) != digest or task.done():
                task.cancel()
                del self._tasks[channel_id]
                if config is None:
                    self.status.pop(channel_id, None)
        for channel_id, config in wanted.items():
            if channel_id not in self._tasks:
                task = asyncio.get_running_loop().create_task(self._poll(channel_id, config), name=f"telegram-{channel_id[:8]}")
                self._tasks[channel_id] = (_digest(config), task)

    async def _poll(self, channel_id: str, config: dict[str, Any]) -> None:
        state = self.status.setdefault(channel_id, {})
        offset = None
        skipped_backlog = False
        while True:
            try:
                if not skipped_backlog:
                    # Commands sent while the panel was down are not replayed.
                    last = await asyncio.to_thread(self._call, config, "getUpdates", {"offset": -1, "timeout": 0}, 15)
                    offset = (last[-1]["update_id"] + 1) if last else None
                    skipped_backlog = True
                    state.update({"state": "listening", "error": None, "checked_at": int(time.time())})
                body = {"timeout": POLL_SECONDS, "allowed_updates": ["message", "callback_query"]}
                if offset is not None:
                    body["offset"] = offset
                updates = await asyncio.to_thread(self._call, config, "getUpdates", body, POLL_SECONDS + 10)
                state.update({"state": "listening", "error": None, "checked_at": int(time.time())})
                for update in updates or []:
                    offset = int(update.get("update_id", 0)) + 1
                    try:
                        await self.handle(update, config, state)
                    except Exception:
                        LOG.exception("Telegram update failed")
            except asyncio.CancelledError:
                raise
            except TelegramError as exc:
                state.update({"state": "error", "error": exc.code, "checked_at": int(time.time())})
                # Another program (for example Docker-Panel) reading the same bot gets a conflict.
                await asyncio.sleep({"conflict": 60, "unauthorized": 300}.get(exc.code, 15))
            except Exception:
                LOG.exception("Telegram polling failed")
                await asyncio.sleep(15)

    async def handle(self, update: dict[str, Any], config: dict[str, Any], state: dict[str, Any] | None = None) -> None:
        message = update.get("message") if isinstance(update.get("message"), dict) else None
        callback = update.get("callback_query") if isinstance(update.get("callback_query"), dict) else None
        source = message or (callback or {}).get("message") or {}
        chat_id = str((source.get("chat") or {}).get("id", ""))
        if not chat_id or chat_id not in allowed_chats(config):
            if state is not None:
                state["ignored"] = int(state.get("ignored", 0)) + 1
            return
        sender = (message or callback or {}).get("from") or {}
        actor = f"telegram:{chat_id}:{sender.get('username') or sender.get('id') or '?'}"
        allow = bool(config.get("allow_actions"))
        if callback:
            try:
                await asyncio.to_thread(self._call, config, "answerCallbackQuery", {"callback_query_id": callback.get("id")})
            except TelegramError:
                pass
            reply = await self.control.handle_button(str(callback.get("data") or ""), chat_id, actor, allow)
        elif isinstance(message.get("text"), str):
            reply = await self.control.handle_text(message["text"], chat_id, actor, allow)
        else:
            return
        body = {"chat_id": chat_id, "text": reply.text[:4000], "disable_web_page_preview": True}
        markup = keyboard(reply)
        if markup:
            body["reply_markup"] = markup
        await asyncio.to_thread(self._call, config, "sendMessage", body)

    async def run_forever(self) -> None:
        while True:
            try:
                self.reconcile()
            except Exception:
                LOG.exception("Telegram bot reconcile failed")
            try:
                await asyncio.wait_for(self._changed.wait(), timeout=RECONCILE_SECONDS)
            except asyncio.TimeoutError:
                pass
            self._changed.clear()

    def poke(self) -> None:
        """A channel was saved: pick up the change now. Safe to call from any thread."""
        if self._loop is not None and self._changed is not None:
            self._loop.call_soon_threadsafe(self._changed.set)

    def start(self) -> None:
        if self._runner is None or self._runner.done():
            self._loop = asyncio.get_running_loop()
            self._changed = asyncio.Event()
            self._runner = self._loop.create_task(self.run_forever(), name="telegram-bots")

    async def stop(self) -> None:
        tasks = [task for _, task in self._tasks.values()]
        if self._runner is not None:
            tasks.append(self._runner)
        for task in tasks:
            task.cancel()
        for task in tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        self._tasks.clear()
        self._runner = None


def _digest(config: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()
