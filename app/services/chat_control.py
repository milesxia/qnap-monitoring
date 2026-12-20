"""Commands from Telegram and WeCom: NAS status, containers, logs and container
actions behind a confirmation.

Only chats the administrator allowed reach this. Actions also need the
channel's "allow actions" switch and Docker write access; protected
containers and the panel's own container are never shown or touched.
Every action is written to the audit log with the chat as the actor.
"""
from __future__ import annotations

import asyncio
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any

ACTIONS = {"start": "启动", "stop": "停止", "restart": "重启"}
CONFIRM_SECONDS = 120
MAX_LIST = 30
LOG_LINES = 15

HELP = ("可以发送：\n"
        "状态 或 /status：NAS 的 CPU、内存、存储和温度\n"
        "容器 或 /containers：容器列表\n"
        "日志 名称：容器最近的日志\n"
        "启动 / 停止 / 重启 名称：操作容器（需要确认）")


@dataclass
class Reply:
    text: str
    # Telegram inline buttons: rows of (label, callback data up to 64 bytes).
    buttons: list[list[tuple[str, str]]] = field(default_factory=list)


def _bytes(value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(number) < 1024 or unit == "TB":
            return f"{number:.0f} {unit}" if unit == "B" else f"{number:.1f} {unit}"
        number /= 1024
    return "—"


def _percent(value: Any) -> str:
    return f"{float(value):.0f}%" if isinstance(value, (int, float)) else "—"


class ChatControl:
    def __init__(self, app: Any):
        self.app = app
        self._pending: dict[str, tuple[str, str, str, float]] = {}
        self._lock = threading.Lock()

    # ---- helpers ------------------------------------------------------
    @property
    def engine(self):
        return getattr(self.app.state, "docker_engine", None)

    def _containers(self) -> list[dict[str, Any]]:
        from app.services import protected_containers
        from app.services.docker_container_ops import is_management_container
        engine = self.engine
        if engine is None or not getattr(engine, "enabled", False):
            raise LookupError("Docker 没有开启，无法查看容器。")
        items = engine.list_containers(limit=300).get("items") or []
        hidden = {name.casefold() for name in protected_containers.names(self.app.state.app_db)}
        visible = []
        for item in items:
            names = [str(name).lstrip("/") for name in item.get("names") or []]
            name = names[0] if names else item.get("id", "")[:12]
            if name.casefold() in hidden or is_management_container(item.get("id", ""), name):
                continue
            visible.append({"id": item["id"], "name": name, "state": item.get("state", "unknown"), "status": item.get("status", "")})
        return sorted(visible, key=lambda entry: (entry["state"] != "running", entry["name"].casefold()))

    def _find(self, key: str) -> dict[str, Any]:
        key = key.strip()
        items = self._containers()
        for item in items:
            if item["id"].startswith(key.lower()) and len(key) >= 12:
                return item
        matches = [item for item in items if item["name"].casefold() == key.casefold()]
        if not matches:
            matches = [item for item in items if key.casefold() in item["name"].casefold()]
        if len(matches) != 1:
            raise LookupError(f"没有找到容器“{key}”。" if not matches else f"有 {len(matches)} 个容器名字包含“{key}”，请写完整名称。")
        return matches[0]

    def _audit(self, actor: str, action: str, detail: dict[str, Any]) -> None:
        try:
            self.app.state.app_db.audit({"id": None, "username": actor[:80], "role": "chat"}, action, detail)
        except Exception:
            pass

    # ---- replies ------------------------------------------------------
    async def status(self) -> Reply:
        collectors = getattr(self.app.state, "collectors", None)
        if collectors is None:
            return Reply("监控数据还没有准备好，请稍后再试。")
        try:
            data = await collectors.summary()
        except Exception:
            return Reply("暂时读不到监控数据，请稍后再试。")
        device = data.get("device") or {}
        lines = [f"{device.get('hostname') or 'NAS'}（{device.get('model') or 'QNAP'}）",
                 f"CPU：{_percent(data.get('cpu_percent'))}",
                 f"内存：{_percent(data.get('memory_percent'))}（已用 {_bytes(data.get('memory_used_bytes'))} / {_bytes(data.get('memory_total_bytes'))}）",
                 f"存储：{_percent(data.get('storage_used_percent'))}（剩余 {_bytes(data.get('storage_free_bytes'))}）"]
        if isinstance(data.get("cpu_temperature"), (int, float)):
            lines.append(f"CPU 温度：{data['cpu_temperature']:.0f}°C")
        if isinstance(data.get("system_temperature"), (int, float)):
            lines.append(f"系统温度：{data['system_temperature']:.0f}°C")
        if isinstance(data.get("uptime_seconds"), (int, float)):
            days, rest = divmod(int(data["uptime_seconds"]), 86400)
            lines.append(f"已运行：{days} 天 {rest // 3600} 小时")
        try:
            items = await asyncio.to_thread(self._containers)
            running = sum(1 for item in items if item["state"] == "running")
            lines.append(f"容器：{running} 个运行中，共 {len(items)} 个")
        except LookupError:
            pass
        return Reply("\n".join(lines))

    async def container_list(self) -> Reply:
        try:
            items = await asyncio.to_thread(self._containers)
        except LookupError as exc:
            return Reply(str(exc))
        if not items:
            return Reply("没有可以显示的容器。")
        marks = {"running": "🟢", "exited": "🔴", "dead": "🔴", "paused": "🟡", "restarting": "🟡"}
        shown = items[:MAX_LIST]
        lines = [f"{marks.get(item['state'], '⚪')} {item['name']}" for item in shown]
        if len(items) > MAX_LIST:
            lines.append(f"……还有 {len(items) - MAX_LIST} 个")
        buttons = [[(item["name"][:30], f"c:{item['id'][:12]}")] for item in shown]
        return Reply("容器（点一个查看和操作）：\n" + "\n".join(lines), buttons)

    async def container_detail(self, key: str) -> Reply:
        try:
            item = await asyncio.to_thread(self._find, key)
        except LookupError as exc:
            return Reply(str(exc))
        short = item["id"][:12]
        row = [(ACTIONS["start"], f"a:start:{short}")] if item["state"] != "running" else \
              [(ACTIONS["restart"], f"a:restart:{short}"), (ACTIONS["stop"], f"a:stop:{short}")]
        return Reply(f"{item['name']}\n状态：{item['status'] or item['state']}", [row + [("日志", f"l:{short}")]])

    async def logs(self, key: str) -> Reply:
        try:
            item = await asyncio.to_thread(self._find, key)
            result = await asyncio.to_thread(self.engine.container_logs, item["id"], LOG_LINES, False)
        except LookupError as exc:
            return Reply(str(exc))
        except Exception:
            return Reply("读取日志失败。")
        lines = [entry.get("text", "") for entry in result.get("lines") or []][-LOG_LINES:]
        text = "\n".join(lines)[-3000:] or "（没有日志）"
        return Reply(f"{item['name']} 最近的日志：\n{text}")

    def _actions_allowed(self, allow_actions: bool) -> str | None:
        if not allow_actions:
            return "这个渠道没有开启容器操作。管理员可以在“消息通知”里编辑渠道，打开“允许操作容器”。"
        if not getattr(self.engine, "mutations_enabled", False):
            return "面板没有开启 Docker 写操作（QNAP_DOCKER_MUTATIONS_ENABLED）。"
        return None

    async def ask(self, chat_key: str, action: str, key: str, allow_actions: bool) -> Reply:
        if action not in ACTIONS:
            return Reply(HELP)
        refused = self._actions_allowed(allow_actions)
        if refused:
            return Reply(refused)
        try:
            item = await asyncio.to_thread(self._find, key)
        except LookupError as exc:
            return Reply(str(exc))
        nonce = secrets.token_hex(3)
        with self._lock:
            now = time.time()
            for stale in [token for token, entry in self._pending.items() if entry[3] < now]:
                del self._pending[stale]
            self._pending[nonce] = (chat_key, action, item["id"], now + CONFIRM_SECONDS)
            self._pending[f"last:{chat_key}"] = (chat_key, action, item["id"], now + CONFIRM_SECONDS)
        return Reply(f"确定要{ACTIONS[action]}“{item['name']}”吗？（2 分钟内有效，文字消息可回复“确认”）",
                     [[(f"确认{ACTIONS[action]}", f"y:{nonce}"), ("取消", "n")]])

    async def confirm(self, chat_key: str, nonce: str | None, actor: str, allow_actions: bool) -> Reply:
        with self._lock:
            entry = self._pending.pop(nonce if nonce else f"last:{chat_key}", None)
            if entry and not nonce:
                # The button for the same request stops working too.
                for token in [token for token, value in self._pending.items() if value[:3] == entry[:3]]:
                    del self._pending[token]
        if entry is None or entry[0] != chat_key or entry[3] < time.time():
            return Reply("这个确认已经过期或已经执行过了，请重新发起。")
        refused = self._actions_allowed(allow_actions)
        if refused:
            return Reply(refused)
        _, action, container_id, _ = entry
        try:
            item = await asyncio.to_thread(self._find, container_id)
            await asyncio.to_thread(getattr(self.engine, f"{action}_container"), item["id"])
        except LookupError as exc:
            return Reply(str(exc))
        except Exception as exc:
            self._audit(actor, f"chat.container.{action}", {"container": container_id[:12], "result": "failed", "error": type(exc).__name__})
            return Reply(f"{ACTIONS[action]}失败：{getattr(exc, 'code', type(exc).__name__)}")
        self._audit(actor, f"chat.container.{action}", {"container": item["name"], "result": "success"})
        return Reply(f"已{ACTIONS[action]}“{item['name']}”。")

    # ---- entry points ---------------------------------------------------
    async def handle_text(self, text: str, chat_key: str, actor: str, allow_actions: bool) -> Reply:
        words = re.sub(r"@\w+", "", str(text or "")).strip().split(maxsplit=1)
        if not words:
            return Reply(HELP)
        command, rest = words[0].lower().lstrip("/"), (words[1] if len(words) > 1 else "").strip()
        if command in {"status", "状态"}:
            return await self.status()
        if command in {"containers", "容器", "docker"}:
            return await self.container_list() if not rest else await self.container_detail(rest)
        if command in {"logs", "log", "日志"} and rest:
            return await self.logs(rest)
        mapping = {"start": "start", "启动": "start", "stop": "stop", "停止": "stop", "restart": "restart", "重启": "restart"}
        if command in mapping and rest:
            return await self.ask(chat_key, mapping[command], rest, allow_actions)
        if command in {"确认", "confirm", "yes"}:
            return await self.confirm(chat_key, None, actor, allow_actions)
        return Reply(HELP)

    async def handle_button(self, data: str, chat_key: str, actor: str, allow_actions: bool) -> Reply:
        kind, _, rest = str(data or "").partition(":")
        if kind == "c":
            return await self.container_detail(rest)
        if kind == "l":
            return await self.logs(rest)
        if kind == "a":
            action, _, key = rest.partition(":")
            return await self.ask(chat_key, action, key, allow_actions)
        if kind == "y":
            return await self.confirm(chat_key, rest, actor, allow_actions)
        if kind == "n":
            return Reply("已取消。")
        return Reply(HELP)
