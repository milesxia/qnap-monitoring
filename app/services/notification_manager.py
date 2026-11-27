from __future__ import annotations

import asyncio
import json
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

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
            except Exception:
                pass
            await asyncio.sleep(15)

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

    @staticmethod
    def validate_channel(kind: str, name: str, config: dict[str, Any]):
        if kind == "telegram":
            token = str(config.get("bot_token", ""))
            chat_id = str(config.get("chat_id", ""))
            if not re.fullmatch(r"\d{5,15}:[A-Za-z0-9_-]{20,}", token) or not re.fullmatch(r"-?\d{1,20}", chat_id):
                raise ValueError("invalid_telegram_config")
            return {"bot_token": token, "chat_id": chat_id}
        if kind == "wecom":
            url = str(config.get("webhook_url", ""))
            parsed = urllib.parse.urlsplit(url)
            if parsed.scheme != "https" or parsed.hostname != "qyapi.weixin.qq.com" or parsed.path != "/cgi-bin/webhook/send" or not parsed.query.startswith("key=") or parsed.username or parsed.password:
                raise ValueError("invalid_wecom_webhook")
            return {"webhook_url": url}
        raise ValueError("unsupported_channel")

    def save_channel(self, kind: str, name: str, config: dict[str, Any], enabled: bool = True, channel_id: str | None = None):
        import uuid
        if not name.strip() or len(name) > 80:
            raise ValueError("invalid_channel_name")
        clean = self.validate_channel(kind, name, config)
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
        await self._send(row["kind"], config, "QNAP Monitoring 通知测试：通道配置正常。")
        return {"ok": True}

    async def dispatch_pending(self, limit: int = 20):
        results = []
        for row in self.store.claim_due_deliveries(limit):
            try:
                config = self.decrypt(row["config_encrypted"])
                payload = json.loads(row["payload_json"])
                message = self._format_message(row["event_type"], payload)
                await self._send(row["kind"], config, message)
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
        parts = [f"QNAP Monitoring · {event_type}"]
        for key, value in payload.items():
            if key.lower() in {"message", "name", "container", "project", "service", "status", "reason", "image", "job_id", "error_code", "action", "provider_id", "instance_id", "latency_ms"}:
                parts.append(f"{key}: {str(value)[:500]}")
        return "\n".join(parts)[:3500]

    async def _send(self, kind: str, config: dict[str, Any], message: str):
        if kind == "telegram":
            url = "https://api.telegram.org/bot" + config["bot_token"] + "/sendMessage"
            body = json.dumps({"chat_id": config["chat_id"], "text": message, "disable_web_page_preview": True}).encode()
        elif kind == "wecom":
            url = config["webhook_url"]
            body = json.dumps({"msgtype": "text", "text": {"content": message}}).encode()
        else:
            raise ValueError("unsupported_channel")
        def send():
            class NoRedirect(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, req, fp, code, msg, headers, newurl):
                    return None
            opener = urllib.request.build_opener(NoRedirect())
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
            with opener.open(req, timeout=8) as response:
                raw = response.read(65536)
                if response.status < 200 or response.status >= 300:
                    raise RuntimeError("notification_http_error")
                if kind == "wecom":
                    data = json.loads(raw or b"{}")
                    if data.get("errcode", 0) != 0:
                        raise RuntimeError("wecom_rejected")
                if kind == "telegram":
                    data = json.loads(raw or b"{}")
                    if not data.get("ok"):
                        raise RuntimeError("telegram_rejected")
        await asyncio.to_thread(send)
