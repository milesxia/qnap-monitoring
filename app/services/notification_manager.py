from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from app.services import host_network
from app.services.loop_guard import LoopGuard
from app.storage.notification_store import NotificationStore

EVENT_TYPES = {
    "container.abnormal_stop", "container.recovered", "container.healthcheck_failed",
    "image.update_found", "image.update_success", "image.update_failure",
    "schedule.success", "schedule.failure", "agent.online", "agent.offline",
    "agent.expiry_warning", "compose.task_result", "backup.result", "docker.engine_unavailable",
    "integration.connection_failed", "integration.connection_recovered",
    "integration.action_failed", "integration.action_success",
}
_SECRET_KEYS = re.compile(r"(?i)(token|password|secret|authorization|api[_-]?key|webhook)")


def redact(value: Any, depth: int = 0):
    if depth > 8:
        return "[truncated]"
    if isinstance(value, dict):
        return {str(k): ("[redacted]" if _SECRET_KEYS.search(str(k)) else redact(v, depth + 1)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v, depth + 1) for v in value[:100]]
    if isinstance(value, str):
        value = re.sub(r"(?i)(bot\d+:[A-Za-z0-9_-]{20,})", "[redacted]", value)
        value = re.sub(r"(?i)([?&](?:key|token|access_token|api_key|password)=)[^&\s]+", r"\1[redacted]", value)
        return value[:2000]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:500]


class NotificationManager:
    def __init__(self, db_path: str | Path, data_dir: str | Path):
        self.store = NotificationStore(db_path)
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.key_path = self.data_dir / "notifications.key"
        self.fernet = Fernet(self._load_key())
        self._worker_task = None
        self.worker_seconds = 15
        self.loop_guard = LoopGuard(logging.getLogger("qnap.notifications"), "Notification sending")

    def ensure_worker(self):
        if self._worker_task is None or self._worker_task.done():
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                return
            self._worker_task = loop.create_task(self._worker(), name="qnap-notification-dispatcher")

    async def _worker(self):
        while True:
            try:
                await self.dispatch_pending(50)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.loop_guard.failed(exc)
            await asyncio.sleep(self.worker_seconds)

    def _load_key(self):
        if self.key_path.is_symlink():
            raise RuntimeError("notification_key_symlink_rejected")
        if self.key_path.exists():
            if self.key_path.stat().st_mode & 0o077:
                raise RuntimeError("notification_key_permissions_invalid")
            key = self.key_path.read_bytes()
            Fernet(key)
            return key
        key = Fernet.generate_key()
        fd = self.key_path.open("xb")
        try:
            fd.write(key)
            fd.flush()
        finally:
            fd.close()
        self.key_path.chmod(0o600)
        return key

    def encrypt(self, config: dict[str, Any]) -> str:
        return self.fernet.encrypt(json.dumps(config, separators=(",", ":")).encode()).decode()

    def decrypt(self, token: str) -> dict[str, Any]:
        try:
            return json.loads(self.fernet.decrypt(token.encode()).decode())
        except (InvalidToken, ValueError, json.JSONDecodeError):
            raise RuntimeError("notification_secret_unavailable")

    # Fields that hold credentials. They are never returned by the API, and an
    # empty value on update keeps the stored one.
    SECRET_FIELDS = {
        "telegram": ("bot_token",),
        "wecom": ("webhook_url",),
        "dingtalk": ("webhook_url", "secret"),
        "feishu": ("webhook_url", "secret"),
        "email": ("password",),
        "wecom_app": ("secret", "token", "encoding_aes_key"),
    }

    @staticmethod
    def _https_url(raw: Any, error: str):
        url = str(raw or "").strip()
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
            raise ValueError(error)
        return url, parsed

    @staticmethod
    def validate_channel(kind: str, name: str, config: dict[str, Any]):
        if kind == "telegram":
            token = str(config.get("bot_token", "")).strip()
            chat_id = str(config.get("chat_id", "")).strip()
            if not re.fullmatch(r"\d{5,15}:[A-Za-z0-9_-]{20,}", token) or not re.fullmatch(r"-?\d{1,20}|@[A-Za-z0-9_]{5,32}", chat_id):
                raise ValueError("invalid_telegram_config")
            clean = {"bot_token": token, "chat_id": chat_id}
            # Buttons and commands: off unless asked for; actions need their own switch.
            clean["interactive"] = _flag(config.get("interactive"))
            clean["allow_actions"] = _flag(config.get("allow_actions"))
            chats = _list(config.get("allowed_chat_ids"))
            if len(chats) > 10 or not all(re.fullmatch(r"-?\d{1,20}", item) for item in chats):
                raise ValueError("invalid_telegram_allowed_chats")
            clean["allowed_chat_ids"] = chats
            if clean["interactive"] and not chats and not chat_id.lstrip("-").isdigit():
                raise ValueError("invalid_telegram_allowed_chats")
            api_base = str(config.get("api_base", "") or "").strip().rstrip("/")
            if api_base and api_base != DEFAULT_TELEGRAM_API:
                _, parsed = NotificationManager._https_url(api_base, "invalid_telegram_api_base")
                if parsed.query:
                    raise ValueError("invalid_telegram_api_base")
                clean["api_base"] = api_base
            return clean
        if kind == "wecom":
            url, parsed = NotificationManager._https_url(config.get("webhook_url"), "invalid_wecom_webhook")
            if parsed.hostname != "qyapi.weixin.qq.com" or parsed.path != "/cgi-bin/webhook/send" or not parsed.query.startswith("key="):
                raise ValueError("invalid_wecom_webhook")
            return {"webhook_url": url}
        if kind == "dingtalk":
            url, parsed = NotificationManager._https_url(config.get("webhook_url"), "invalid_dingtalk_webhook")
            if parsed.hostname != "oapi.dingtalk.com" or parsed.path != "/robot/send" or not parsed.query.startswith("access_token="):
                raise ValueError("invalid_dingtalk_webhook")
            secret = str(config.get("secret", "") or "").strip()
            if secret and not re.fullmatch(r"SEC[A-Za-z0-9]{20,128}", secret):
                raise ValueError("invalid_dingtalk_secret")
            return {"webhook_url": url, **({"secret": secret} if secret else {})}
        if kind == "feishu":
            url, parsed = NotificationManager._https_url(config.get("webhook_url"), "invalid_feishu_webhook")
            if parsed.hostname not in {"open.feishu.cn", "open.larksuite.com"} or not re.fullmatch(r"/open-apis/bot/v2/hook/[A-Za-z0-9-]{8,64}", parsed.path):
                raise ValueError("invalid_feishu_webhook")
            secret = str(config.get("secret", "") or "").strip()
            if secret and not re.fullmatch(r"[A-Za-z0-9]{8,128}", secret):
                raise ValueError("invalid_feishu_secret")
            return {"webhook_url": url, **({"secret": secret} if secret else {})}
        if kind == "email":
            host = str(config.get("smtp_host", "")).strip().lower()
            if not re.fullmatch(r"[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?", host):
                raise ValueError("invalid_smtp_host")
            security = str(config.get("security", "ssl")).strip().lower()
            if security not in {"ssl", "starttls", "none"}:
                raise ValueError("invalid_smtp_security")
            try:
                port = int(config.get("smtp_port") or {"ssl": 465, "starttls": 587, "none": 25}[security])
            except (TypeError, ValueError):
                raise ValueError("invalid_smtp_port")
            if not 1 <= port <= 65535:
                raise ValueError("invalid_smtp_port")
            username = str(config.get("username", "") or "").strip()
            password = str(config.get("password", "") or "")
            if any(char in username + password for char in "\r\n") or len(username) > 254 or len(password) > 512:
                raise ValueError("invalid_smtp_credentials")
            if username and security == "none":
                # Never send a mail password over an unencrypted connection.
                raise ValueError("smtp_plaintext_auth_refused")
            from_addr = str(config.get("from_addr", "")).strip()
            raw_to = config.get("to_addrs", [])
            to_addrs = [str(item).strip() for item in (raw_to.split(",") if isinstance(raw_to, str) else raw_to) if str(item).strip()]
            if not _EMAIL.fullmatch(from_addr) or not to_addrs or len(to_addrs) > 10 or not all(_EMAIL.fullmatch(item) for item in to_addrs):
                raise ValueError("invalid_email_address")
            clean = {"smtp_host": host, "smtp_port": port, "security": security, "from_addr": from_addr, "to_addrs": to_addrs}
            if username:
                clean["username"] = username
            if password:
                clean["password"] = password
            return clean
        if kind == "wecom_app":
            corp_id = str(config.get("corp_id", "")).strip()
            agent_id = str(config.get("agent_id", "")).strip()
            secret = str(config.get("secret", "")).strip()
            if not re.fullmatch(r"[A-Za-z0-9]{6,40}", corp_id) or not re.fullmatch(r"\d{1,10}", agent_id) or not re.fullmatch(r"[A-Za-z0-9_-]{20,128}", secret):
                raise ValueError("invalid_wecom_app_config")
            to_user = str(config.get("to_user", "") or "@all").strip()
            if not re.fullmatch(r"@all|[A-Za-z0-9_.@-]{1,64}(\|[A-Za-z0-9_.@-]{1,64}){0,99}", to_user):
                raise ValueError("invalid_wecom_app_config")
            clean = {"corp_id": corp_id, "agent_id": agent_id, "secret": secret, "to_user": to_user,
                     "allow_actions": _flag(config.get("allow_actions"))}
            token = str(config.get("token", "") or "").strip()
            aes_key = str(config.get("encoding_aes_key", "") or "").strip()
            if token or aes_key:
                # Receiving messages needs both, from the app's “API 接收消息” page.
                if not re.fullmatch(r"[A-Za-z0-9]{1,32}", token) or not re.fullmatch(r"[A-Za-z0-9]{43}", aes_key):
                    raise ValueError("invalid_wecom_app_callback")
                clean.update(token=token, encoding_aes_key=aes_key)
            users = _list(config.get("allowed_users"))
            if len(users) > 50 or not all(re.fullmatch(r"[A-Za-z0-9_.@-]{1,64}", item) for item in users):
                raise ValueError("invalid_wecom_app_config")
            clean["allowed_users"] = users
            return clean
        raise ValueError("unsupported_channel")

    @classmethod
    def public_config(cls, kind: str, config: dict[str, Any]) -> dict[str, Any]:
        """The editable, non-secret part of a channel, plus which secrets are set."""
        secrets_ = cls.SECRET_FIELDS.get(kind, ())
        view = {key: value for key, value in config.items() if key not in secrets_}
        view.update({f"has_{key}": bool(config.get(key)) for key in secrets_})
        return view

    def describe_channels(self) -> list[dict[str, Any]]:
        items = []
        for row in self.store.list_channels():
            try:
                config = self.decrypt(self.store.channel_secret(row["channel_id"]) or "")
                row["config"] = self.public_config(row["kind"], config)
            except RuntimeError:
                row["config"] = None
            items.append(row)
        return items

    def save_channel(self, kind: str, name: str, config: dict[str, Any], enabled: bool = True, channel_id: str | None = None):
        import uuid
        if not name.strip() or len(name) > 80:
            raise ValueError("invalid_channel_name")
        merged = dict(config or {})
        if channel_id:
            existing = next((row for row in self.store.list_channels() if row["channel_id"] == channel_id), None)
            if existing is None:
                raise ValueError("channel_not_found")
            if existing["kind"] == kind:
                previous = self.decrypt(self.store.channel_secret(channel_id) or "")
                for key in self.SECRET_FIELDS.get(kind, ()):
                    if not str(merged.get(key, "") or "").strip() and previous.get(key):
                        merged[key] = previous[key]
        clean = self.validate_channel(kind, name, merged)
        channel_id = channel_id or str(uuid.uuid4())
        self.store.save_channel(channel_id, kind, name.strip(), self.encrypt(clean), enabled)
        return channel_id

    async def emit(self, event_type: str, payload: dict[str, Any]):
        if event_type not in EVENT_TYPES:
            raise ValueError("unsupported_event_type")
        return self.store.enqueue_event(event_type, redact(payload))

    async def test_channel(self, channel_id: str):
        encrypted = self.store.channel_secret(channel_id)
        if not encrypted:
            raise ValueError("channel_not_found")
        row = next((r for r in self.store.list_channels() if r["channel_id"] == channel_id), None)
        if not row:
            raise ValueError("channel_not_found")
        config = self.decrypt(encrypted)
        await self._send(row["kind"], config, "QNAP Monitoring 通知测试\n通道配置正常，可以接收告警。")
        return {"ok": True}

    async def dispatch_pending(self, limit: int = 20):
        results = []
        for row in self.store.claim_due_deliveries(limit):
            try:
                config = self.decrypt(row["config_encrypted"])
                payload = json.loads(row["payload_json"])
                message = self._format_message(row["event_type"], payload)
                await self._send(row["kind"], config, message, self._buttons(row["kind"], config, payload))
                self.store.mark_delivery(row["delivery_id"], True)
                results.append({"delivery_id": row["delivery_id"], "status": "delivered"})
            except Exception as exc:
                attempts = int(row["attempt_count"]) + 1
                retry_at = int(time.time()) + min(3600, 30 * (2 ** min(attempts, 6))) if attempts < 4 else None
                code = getattr(exc, "code", None) or type(exc).__name__
                self.store.mark_delivery(row["delivery_id"], False, str(code)[:80], retry_at)
                results.append({"delivery_id": row["delivery_id"], "status": "retry" if retry_at else "failed"})
        return results

    @staticmethod
    def _format_message(event_type: str, payload: dict[str, Any]):
        parts = [f"QNAP Monitoring · {EVENT_LABELS.get(event_type, event_type)}"]
        for key, value in payload.items():
            label = PAYLOAD_LABELS.get(str(key).lower())
            if label:
                parts.append(f"{label}：{str(value)[:500]}")
        return "\n".join(parts)[:3500]

    @staticmethod
    def _buttons(kind: str, config: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any] | None:
        """Telegram alerts about a container get a button that opens its actions."""
        name = str(payload.get("container") or "")
        if kind != "telegram" or not config.get("interactive") or not name or len(("c:" + name).encode()) > 64:
            return None
        return {"inline_keyboard": [[{"text": "查看和操作", "callback_data": "c:" + name}]]}

    async def _send(self, kind: str, config: dict[str, Any], message: str, markup: dict[str, Any] | None = None):
        if kind == "email":
            await asyncio.to_thread(_send_email, config, message)
            return
        if kind == "wecom_app":
            from app.services.wecom_app import WeComError, send_text
            try:
                await asyncio.to_thread(send_text, config, message)
            except WeComError as exc:
                raise NotificationSendError(exc.code) from None
            return
        if kind == "telegram":
            base = config.get("api_base") or DEFAULT_TELEGRAM_API
            url = base.rstrip("/") + "/bot" + config["bot_token"] + "/sendMessage"
            body = {"chat_id": config["chat_id"], "text": message, "disable_web_page_preview": True}
            if markup:
                body["reply_markup"] = markup
        elif kind == "wecom":
            url = config["webhook_url"]
            body = {"msgtype": "text", "text": {"content": message}}
        elif kind == "dingtalk":
            url = config["webhook_url"]
            if config.get("secret"):
                timestamp = str(round(time.time() * 1000))
                digest = hmac.new(config["secret"].encode(), f"{timestamp}\n{config['secret']}".encode(), hashlib.sha256).digest()
                url += "&timestamp=" + timestamp + "&sign=" + urllib.parse.quote_plus(base64.b64encode(digest))
            body = {"msgtype": "text", "text": {"content": message}}
        elif kind == "feishu":
            url = config["webhook_url"]
            body = {"msg_type": "text", "content": {"text": message}}
            if config.get("secret"):
                timestamp = str(int(time.time()))
                digest = hmac.new(f"{timestamp}\n{config['secret']}".encode(), digestmod=hashlib.sha256).digest()
                body.update(timestamp=timestamp, sign=base64.b64encode(digest).decode())
        else:
            raise NotificationSendError("unsupported_channel")
        await asyncio.to_thread(_post_json, kind, url, body)


class NotificationSendError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


DEFAULT_TELEGRAM_API = "https://api.telegram.org"
_EMAIL = re.compile(r"[^@\s<>,;\"']{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,63}")

EVENT_LABELS = {
    "container.abnormal_stop": "容器异常停止",
    "container.recovered": "容器已恢复",
    "container.healthcheck_failed": "容器健康检查失败",
    "image.update_found": "发现镜像更新",
    "image.update_success": "镜像更新成功",
    "image.update_failure": "镜像更新失败",
    "schedule.success": "定时任务成功",
    "schedule.failure": "定时任务失败",
    "agent.online": "Agent 上线",
    "agent.offline": "Agent 离线",
    "agent.expiry_warning": "Agent 凭据即将过期",
    "compose.task_result": "Compose 任务结果",
    "backup.result": "备份结果",
    "docker.engine_unavailable": "Docker 引擎不可用",
    "integration.connection_failed": "集成服务连接失败",
    "integration.connection_recovered": "集成服务已恢复",
    "integration.action_failed": "集成操作失败",
    "integration.action_success": "集成操作成功",
}

PAYLOAD_LABELS = {
    "message": "说明", "name": "名称", "container": "容器", "project": "项目", "service": "服务",
    "status": "状态", "reason": "原因", "image": "镜像", "job_id": "任务", "error_code": "错误码",
    "action": "操作", "provider_id": "服务类型", "instance_id": "实例", "latency_ms": "延迟（毫秒）",
}


def _flag(value: Any) -> bool:
    return value is True or str(value).strip().lower() in {"true", "1", "on", "yes"}


def _list(value: Any) -> list[str]:
    items = value.split(",") if isinstance(value, str) else value if isinstance(value, list) else []
    return [str(item).strip() for item in items if str(item).strip()]


def _post_json(kind: str, url: str, body: dict[str, Any]) -> None:
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    handlers = [NoRedirect()]
    if kind == "telegram":
        from app.services import outbound_proxy
        handlers.insert(0, outbound_proxy.handler("telegram"))
    opener = urllib.request.build_opener(*handlers, *host_network.handlers())
    request = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST")
    try:
        with opener.open(request, timeout=8) as response:
            raw = response.read(65536)
    except urllib.error.HTTPError as exc:
        raise NotificationSendError(f"http_{exc.code}") from None
    except (TimeoutError, socket.timeout):
        raise NotificationSendError("timeout") from None
    except urllib.error.URLError as exc:
        raise NotificationSendError("timeout" if isinstance(exc.reason, (TimeoutError, socket.timeout)) else "network_error") from None
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        raise NotificationSendError("invalid_response") from None
    if kind == "telegram" and not data.get("ok"):
        raise NotificationSendError("telegram_rejected")
    if kind in {"wecom", "dingtalk"} and data.get("errcode", 0) != 0:
        raise NotificationSendError(f"{kind}_rejected")
    if kind == "feishu" and data.get("code", data.get("StatusCode", 0)) != 0:
        raise NotificationSendError("feishu_rejected")


def _send_email(config: dict[str, Any], message: str) -> None:
    import smtplib
    import ssl
    from email.message import EmailMessage
    from email.utils import formatdate, make_msgid

    mail = EmailMessage()
    mail["Subject"] = message.split("\n", 1)[0][:200]
    mail["From"] = config["from_addr"]
    mail["To"] = ", ".join(config["to_addrs"])
    mail["Date"] = formatdate(localtime=True)
    mail["Message-ID"] = make_msgid(domain=config["from_addr"].rsplit("@", 1)[-1])
    mail.set_content(message)
    context = ssl.create_default_context()
    host, port, security = config["smtp_host"], int(config["smtp_port"]), config.get("security", "ssl")
    try:
        if security == "ssl":
            client = smtplib.SMTP_SSL(host, port, timeout=10, context=context)
        else:
            client = smtplib.SMTP(host, port, timeout=10)
        with client:
            if security == "starttls":
                client.starttls(context=context)
            if config.get("username"):
                client.login(config["username"], config.get("password", ""))
            client.send_message(mail)
    except smtplib.SMTPAuthenticationError:
        raise NotificationSendError("smtp_auth_failed") from None
    except smtplib.SMTPRecipientsRefused:
        raise NotificationSendError("smtp_recipient_refused") from None
    except smtplib.SMTPNotSupportedError:
        raise NotificationSendError("smtp_starttls_unsupported") from None
    except ssl.SSLError:
        raise NotificationSendError("smtp_tls_failed") from None
    except (TimeoutError, socket.timeout):
        raise NotificationSendError("timeout") from None
    except smtplib.SMTPException:
        raise NotificationSendError("smtp_error") from None
    except OSError:
        raise NotificationSendError("smtp_connect_failed") from None
