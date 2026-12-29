from __future__ import annotations

import asyncio
import inspect
import logging
import re
import time
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import urlsplit, urlunsplit

from app.services.app_catalog import provider_of
from app.services.integration_engine.adapters import ADAPTERS, IntegrationError, QnapLocalAdapter
from app.services.integration_engine.addresses import tidy_address
from app.services.integration_engine.diagnosis import KEY_CODES, better_address, diagnose
from app.services.integration_engine.http import safe_json
from app.services.integration_engine.catalog import PROVIDER_BY_ID, catalog_public, get_provider
from app.services.integration_engine.panels import PANELS, ready as panel_ready
from app.services.integration_engine.security import IntegrationSecurityError, validate_base_url
from app.services.integration_engine.store import IntegrationStore
from app.services.integration_engine.widgets import Pictures, build as build_widget
from app.services.loop_guard import LoopGuard

# Seconds between readings while the home page is open: who is watching and what is downloading
# should not lag a minute behind.
LIVELY = {"emby": 15, "jellyfin": 15, "plex": 15, "nextemby": 15, "novaemby": 15, "navidrome": 15, "subsonic": 15, "audiobookshelf": 20, "qbittorrent": 10, "transmission": 10,
          "aria2": 10, "metube": 10, "ytdlp_webui": 10, "sabnzbd": 10, "nzbget": 10, "clouddrive2": 15, "moviepilot_v3": 30, "home_assistant": 20, "frigate": 30, "uptime_kuma": 30, "nezha": 15, "ollama": 30}
# These only checked the address before 11.0.0-alpha.9; a connection without a key goes on doing that.
ADDRESS_ONLY = {"npm", "lucky", "pihole", "uptime_kuma", "portainer", "gitea"}
NO_KEY = {"api_key_required", "token_required", "credentials_required"}

LOG = logging.getLogger("qnap.integrations")

EventCallback = Callable[[str, dict[str, Any]], Awaitable[None]]


class IntegrationManager:
    def __init__(self, data_dir: str | Path, *, local_qnap_provider: Callable[[], Any] | None = None,
                 event_callback: EventCallback | None = None):
        self.store = IntegrationStore(data_dir)
        self.local_qnap_provider = local_qnap_provider
        self.event_callback = event_callback
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self._locks: dict[str, asyncio.Lock] = {}
        self._poll_semaphore = asyncio.Semaphore(8)
        self._qnap_local = QnapLocalAdapter()
        self.pictures = Pictures()
        self.poll_tick = 5.0
        self.loop_guard = LoopGuard(logging.getLogger("qnap.integrations"), "Integration polling")

    async def start(self) -> None:
        self.ensure_local_qnap_instance()
        if self._task is None or self._task.done():
            self._stop.clear()
            self._task = asyncio.create_task(self._poll_loop(), name="qnap-integration-poller")

    async def stop(self) -> None:
        self._stop.set()
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def ensure_local_qnap_instance(self) -> str:
        existing = next((item for item in self.store.list_instances() if item.get("provider_id") == "qnap_local"), None)
        if existing:
            return str(existing["instance_id"])
        return self.store.create_instance(
            "qnap_local", "本机 QNAP NAS", "", {}, {"source": "existing_collectors"}, True, 10, True,
            instance_id="qnap-local",
        )

    def catalog(self) -> list[dict[str, Any]]:
        return catalog_public()

    def _validate_instance(self, provider_id: str, name: str, base_url: str, credentials: dict[str, Any] | None,
                           settings: dict[str, Any] | None, poll_interval: int) -> tuple[str, dict[str, Any], int]:
        get_provider(provider_id)  # raises ValueError for an unknown provider
        clean_name = str(name or "").strip()
        clean_settings = settings if isinstance(settings, dict) else {}
        if not clean_name or len(clean_name) > 100:
            raise IntegrationError("invalid_instance_name", "实例名称必须是 1 到 100 个字符。", 422)
        if provider_id == "qnap_local":
            clean_url = ""
        elif provider_id == "qnap_qts_api":
            try:
                clean_url = validate_base_url(base_url)
            except IntegrationSecurityError as exc:
                raise IntegrationError(str(exc), "设置的 QNAP 地址不正确。", 422) from exc
            if urlsplit(clean_url).scheme != "https":
                raise IntegrationError("qnap_https_required", "QNAP QTS 接口会发送 NAS 的账号密码，必须使用 HTTPS。", 422)
        elif provider_id == "qnap_snmp":
            raw_target = str(base_url or clean_settings.get("host", "")).strip()
            if raw_target and "://" not in raw_target:
                raw_target = "snmp://" + raw_target
            parsed = urlsplit(raw_target)
            host = parsed.hostname or ""
            if parsed.scheme != "snmp" or not host or parsed.username or parsed.password or parsed.query or parsed.fragment:
                raise IntegrationError("invalid_snmp_target", "QNAP SNMP 目标必须写成 snmp://主机[:端口]。", 422)
            if not re.fullmatch(r"[A-Za-z0-9_.:%-]{1,253}", host) or host.startswith("-"):
                raise IntegrationError("invalid_snmp_host", "QNAP SNMP 主机不正确。", 422)
            try:
                port = parsed.port or 161
            except ValueError as exc:
                raise IntegrationError("invalid_snmp_port", "QNAP SNMP 端口不正确。", 422) from exc
            if not 1 <= port <= 65535:
                raise IntegrationError("invalid_snmp_port", "QNAP SNMP 端口不正确。", 422)
            netloc_host = f"[{host}]" if ":" in host else host
            clean_url = urlunsplit(("snmp", f"{netloc_host}:{port}", "", "", ""))
        else:
            try:
                clean_url = validate_base_url(tidy_address(provider_id, base_url))
            except IntegrationSecurityError as exc:
                raise IntegrationError(str(exc), "设置的服务地址不正确。", 422) from exc
        clean_credentials = credentials if isinstance(credentials, dict) else {}
        if len(clean_credentials) > 40:
            raise IntegrationError("too_many_credentials", "凭据字段太多。", 422)
        for key, value in clean_credentials.items():
            if len(str(key)) > 80 or len(str(value)) > 4096:
                raise IntegrationError("credential_field_too_large", "有一个凭据字段超过允许的长度。", 422)
        if len(clean_settings) > 80:
            raise IntegrationError("too_many_settings", "集成设置太多。", 422)
        if any(len(str(key)) > 100 for key in clean_settings):
            raise IntegrationError("invalid_setting_key", "有一个集成设置的名称太长。", 422)
        interval = max(5, min(int(poll_interval), 600))
        return clean_url, clean_settings, interval

    def create_instance(self, body: dict[str, Any]) -> dict[str, Any]:
        provider_id = str(body.get("provider_id", "")).strip()
        if provider_id not in PROVIDER_BY_ID:
            raise IntegrationError("unsupported_provider", "不支持这种集成服务。", 422)
        clean_url, clean_settings, interval = self._validate_instance(
            provider_id, body.get("name", ""), body.get("base_url", ""), body.get("credentials"),
            body.get("settings"), body.get("poll_interval", 60),
        )
        try:
            instance_id = self.store.create_instance(
                provider_id, str(body["name"]).strip(), clean_url,
                body.get("credentials") if isinstance(body.get("credentials"), dict) else {},
                clean_settings, bool(body.get("enabled", True)), interval,
                bool(body.get("poll_when_hidden", False)),
            )
        except Exception as exc:
            raise IntegrationError("instance_create_failed", "集成实例没能保存。", 500) from exc
        return self.get_instance(instance_id) or {"instance_id": instance_id}

    def update_instance(self, instance_id: str, body: dict[str, Any]) -> dict[str, Any]:
        current = self.store.get_instance(instance_id, include_secret=False)
        if not current:
            raise IntegrationError("instance_not_found", "没有找到这个集成实例。", 404)
        name_value = body.get("name") if body.get("name") is not None else current["name"]
        base_url_value = body.get("base_url") if body.get("base_url") is not None else current["base_url"]
        settings_value = body.get("settings") if body.get("settings") is not None else current.get("settings", {})
        interval_value = body.get("poll_interval") if body.get("poll_interval") is not None else current["poll_interval"]
        enabled_value = body.get("enabled") if body.get("enabled") is not None else current["enabled"]
        hidden_value = body.get("poll_when_hidden") if body.get("poll_when_hidden") is not None else current["poll_when_hidden"]
        clean_url, clean_settings, interval = self._validate_instance(
            current["provider_id"], name_value, base_url_value,
            body.get("credentials") if "credentials" in body else None, settings_value, interval_value,
        )
        ok = self.store.update_instance(
            instance_id, name=str(name_value).strip(), base_url=clean_url,
            credentials=body.get("credentials") if "credentials" in body else None,
            settings=clean_settings, enabled=bool(enabled_value),
            poll_interval=interval, poll_when_hidden=bool(hidden_value),
        )
        self._forget(current["provider_id"], instance_id)
        if not ok:
            raise IntegrationError("instance_not_found", "没有找到这个集成实例。", 404)
        return self.get_instance(instance_id) or {}

    @staticmethod
    def _forget(provider_id: str, instance_id: str) -> None:
        """Drops the sign-ins and answers an adapter keeps for one connection."""
        adapter = ADAPTERS.get(get_provider(provider_id).adapter)
        if hasattr(adapter, "forget"):
            adapter.forget(instance_id)

    def delete_instance(self, instance_id: str) -> dict[str, Any]:
        item = self.store.get_instance(instance_id)
        if not item:
            raise IntegrationError("instance_not_found", "没有找到这个集成实例。", 404)
        if item["provider_id"] == "qnap_local":
            raise IntegrationError("protected_local_qnap", "内置的本机 QNAP 集成不能删除。", 403)
        self._forget(item["provider_id"], instance_id)
        self.store.delete_instance(instance_id)
        return {"ok": True, "instance_id": instance_id}

    def get_instance(self, instance_id: str) -> dict[str, Any] | None:
        item = self.store.get_instance(instance_id)
        if not item:
            return None
        item["snapshot_state"] = self.store.get_snapshot(instance_id)
        return item

    def widget(self, instance: dict[str, Any], data: dict[str, Any]) -> dict[str, Any] | None:
        """The home page card of a service, or None when it has none of its own."""
        value, references = build_widget(str(instance.get("provider_id")), data)
        if value is not None:
            self.pictures.allow(str(instance["instance_id"]), references)
        return value

    def picture(self, instance_id: str, token: str) -> tuple[str, bytes]:
        instance = self.store.get_runtime_instance(instance_id)
        if not instance or not instance.get("enabled"):
            raise IntegrationError("instance_not_found", "没有找到这个集成实例。", 404)
        return self.pictures.get(instance, token)

    def list_instances(self) -> list[dict[str, Any]]:
        result = []
        for item in self.store.list_instances():
            item["snapshot_state"] = self.store.get_snapshot(item["instance_id"])
            result.append(item)
        return result

    def summary(self) -> dict[str, Any]:
        return self.store.summary()

    def mark_visible(self, instance_id: str, viewer_key: str, visible: bool, ttl_seconds: int = 90) -> dict[str, Any]:
        if not self.store.mark_visible(instance_id, viewer_key, visible, ttl_seconds):
            raise IntegrationError("instance_not_found", "没有找到这个集成实例。", 404)
        return {"ok": True, "visible": bool(visible), "ttl_seconds": max(15, min(int(ttl_seconds), 300)) if visible else 0}

    async def _emit(self, event_type: str, instance: dict[str, Any], payload: dict[str, Any]) -> None:
        safe_payload = {"instance_id": instance.get("instance_id"), "provider_id": instance.get("provider_id"),
                        "name": instance.get("name"), **payload}
        try:
            self.store.add_event(str(instance.get("instance_id")), event_type, safe_payload)
        except Exception:
            pass
        if self.event_callback:
            try:
                await self.event_callback(event_type, safe_payload)
            except Exception:
                # Notification delivery is isolated from integration collection.
                pass

    @staticmethod
    def read(instance: dict[str, Any], *, strict: bool = False) -> dict[str, Any]:
        """Asks a service once. A refused key is told apart from other failures, so that people know what to correct."""
        adapter = ADAPTERS.get(get_provider(instance["provider_id"]).adapter)
        if adapter is None:
            raise IntegrationError("adapter_unavailable", "这个集成的适配程序不可用。", 503)
        try:
            return adapter.collect(instance)
        except (AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
            # Another version answers in another shape: say so instead of "internal error".
            LOG.warning("Unexpected answer from %s: %s", instance["provider_id"], type(exc).__name__)
            raise IntegrationError("unexpected_answer", "服务的回答和预期不一样，可能是它的版本太旧或太新。") from exc
        except IntegrationError as exc:
            if not strict and exc.code in NO_KEY and instance["provider_id"] in ADDRESS_ONLY:
                return ADAPTERS["health"].collect(instance)
            if exc.code == "upstream_http_error" and exc.upstream_status in {401, 403}:
                raise IntegrationError("authentication_failed", "服务拒绝了这个密钥或账号。", 502, exc.upstream_status, exc.request) from exc
            if exc.code == "upstream_http_error" and exc.upstream_status == 404:
                raise IntegrationError("upstream_not_found", "这个地址上没有找到服务的接口，请检查端口。", 502, 404, exc.request) from exc
            raise

    @staticmethod
    def _snapshot(instance: dict[str, Any], data: dict[str, Any], latency: int) -> tuple[str, dict[str, Any]]:
        state = "degraded" if data.get("partial_errors") else "online"
        return state, safe_json({
            "instance_id": instance.get("instance_id"), "provider_id": instance["provider_id"], "name": instance["name"],
            "state": state, "observed_at": int(time.time()), "latency_ms": latency,
            "capability_level": get_provider(instance["provider_id"]).capability_level, "data": data,
        })

    def _trial(self, body: dict[str, Any], instance_id: str | None) -> tuple[dict[str, Any], dict[str, Any] | None, bool]:
        """What the form says, on top of what is stored. Fields left empty keep what was stored before."""
        stored = self.store.get_runtime_instance(instance_id) if instance_id else None
        if instance_id and not stored:
            raise IntegrationError("instance_not_found", "没有找到这个集成实例。", 404)
        provider_id = stored["provider_id"] if stored else str(body.get("provider_id") or "")
        if provider_id not in PANELS:
            raise IntegrationError("unsupported_provider", "不支持这种集成服务。", 422)
        typed = {key: str(value).strip() for key, value in (body.get("credentials") or {}).items() if key in get_provider(provider_id).auth_fields and str(value or "").strip()}
        credentials = {**((stored or {}).get("credentials") or {}), **typed}
        settings = {**((stored or {}).get("settings") or {}), **(body.get("settings") or {})}
        name = str(body.get("name") or (stored or {}).get("name") or get_provider(provider_id).name).strip()
        address = str(body.get("base_url") or (stored or {}).get("base_url") or "")
        clean_url, settings, interval = self._validate_instance(provider_id, name, address, credentials, settings, int((stored or {}).get("poll_interval") or 60))
        trial = {"instance_id": instance_id, "provider_id": provider_id, "name": name, "base_url": clean_url, "credentials": credentials, "settings": settings, "enabled": True, "poll_interval": interval}
        return trial, stored, panel_ready(provider_id, credentials)

    async def test(self, body: dict[str, Any], instance_id: str | None = None, candidates: Callable[[], list[str]] | None = None,
                   failure: IntegrationError | None = None) -> dict[str, Any]:
        """Tries what the form says without storing anything. When the address is the trouble, other likely addresses
        of the same service are tried too."""
        try:
            trial, _, ready = self._trial(body, instance_id)
        except IntegrationError as exc:
            if exc.status_code == 404 or exc.code == "unsupported_provider":
                raise
            return {"ok": False, "url": "", "steps": [{"key": "address", "label": "地址", "state": "bad", "detail": "", "ms": None}], "code": exc.code, "error_code": "ADDRESS",
                    "message": str(exc), "request": "", "hint": "写成 http://NAS的IP:端口，例如 http://192.168.1.10:8096。", "version": "", "partial": [], "better": None}

        def work() -> dict[str, Any]:
            found = diagnose(trial["base_url"], lambda: self.read(trial, strict=True), ready=ready, failure=failure)
            found["better"] = None
            if not found["ok"] and found["code"] not in KEY_CODES and candidates is not None:
                others = [url for url in dict.fromkeys(tidy_address(trial["provider_id"], url) for url in candidates()) if url and url != trial["base_url"]][:10]
                quick = {**trial["settings"], "timeout_seconds": 4, "verify_tls": False}
                # Without a key the most a service can do is ask for one, which is answer enough.
                found["better"] = better_address(others, lambda url: self.read({**trial, "base_url": url, "settings": quick}, strict=True))
            return found

        return await asyncio.to_thread(work)

    async def connect(self, body: dict[str, Any], instance_id: str | None = None) -> dict[str, Any]:
        """Tries an address and key first and stores them only when the service answers, then shows its panel."""
        trial, stored, ready = self._trial(body, instance_id)
        if not ready:
            raise IntegrationError("credentials_required", "请先填写密钥或账号。", 422)
        provider_id, name, clean_url, credentials, settings, interval = (trial[key] for key in ("provider_id", "name", "base_url", "credentials", "settings", "poll_interval"))
        started = time.monotonic()
        data = await asyncio.to_thread(lambda: self.read(trial, strict=True))
        latency = int((time.monotonic() - started) * 1000)
        if stored:
            self.store.update_instance(instance_id, name=name, base_url=clean_url, credentials=credentials, settings=settings, enabled=True,
                                       poll_interval=interval, poll_when_hidden=bool(stored.get("poll_when_hidden")))
        else:
            instance_id = self.store.create_instance(provider_id, name, clean_url, credentials, settings, True, interval, False)
        state, snapshot = self._snapshot({**trial, "instance_id": instance_id}, data, latency)
        self.store.save_snapshot(instance_id, state, snapshot, latency, None)
        return self.get_instance(instance_id) or {}

    async def refresh(self, instance_id: str, reason: str = "manual") -> dict[str, Any]:
        lock = self._locks.setdefault(instance_id, asyncio.Lock())
        async with lock:
            instance = self.store.get_runtime_instance(instance_id)
            if not instance:
                raise IntegrationError("instance_not_found", "没有找到这个集成实例。", 404)
            if not instance["enabled"]:
                raise IntegrationError("instance_disabled", "这个集成实例已停用。", 409)
            previous = self.store.get_snapshot(instance_id) or {}
            previous_state = previous.get("state", "unknown")
            started = time.monotonic()
            try:
                provider = get_provider(instance["provider_id"])
                if provider.adapter == "qnap_local":
                    if not self.local_qnap_provider:
                        raise IntegrationError("local_qnap_metrics_unavailable", "本机 QNAP 监控数据不可用。", 503)
                    value = self.local_qnap_provider()
                    if inspect.isawaitable(value):
                        value = await value
                    snapshot = self._qnap_local.collect_from_summary(value)
                else:
                    snapshot = await asyncio.to_thread(self.read, instance)
                latency = int((time.monotonic() - started) * 1000)
                state, normalized = self._snapshot(instance, snapshot, latency)
                self.store.save_snapshot(instance_id, state, normalized, latency, None)
                if previous_state in {"offline", "unknown"}:
                    await self._emit("integration.connection_recovered", instance, {"status": state, "latency_ms": latency, "reason": reason})
                return {"ok": True, "snapshot": normalized}
            except IntegrationError as exc:
                latency = int((time.monotonic() - started) * 1000)
                error_snapshot = {
                    "instance_id": instance_id, "provider_id": instance["provider_id"], "name": instance["name"],
                    "state": "offline", "observed_at": int(time.time()), "latency_ms": latency,
                    "capability_level": get_provider(instance["provider_id"]).capability_level,
                    "error": {"code": exc.code, "message": str(exc), "error_code": exc.shown},
                }
                self.store.save_snapshot(instance_id, "offline", error_snapshot, latency, exc.code)
                if previous_state != "offline":
                    await self._emit("integration.connection_failed", instance, {"error_code": exc.code, "reason": reason})
                raise
            except Exception as exc:
                latency = int((time.monotonic() - started) * 1000)
                error_snapshot = {
                    "instance_id": instance_id, "provider_id": instance["provider_id"], "name": instance["name"],
                    "state": "offline", "observed_at": int(time.time()), "latency_ms": latency,
                    "capability_level": get_provider(instance["provider_id"]).capability_level,
                    "error": {"code": "adapter_internal_error", "message": "集成适配程序出错。", "error_code": "INTERNAL_ERROR"},
                }
                self.store.save_snapshot(instance_id, "offline", error_snapshot, latency, "adapter_internal_error")
                if previous_state != "offline":
                    await self._emit("integration.connection_failed", instance, {"error_code": "adapter_internal_error", "reason": reason})
                raise IntegrationError("adapter_internal_error", "集成适配程序出错。", 502) from exc

    async def test_connection(self, instance_id: str) -> dict[str, Any]:
        result = await self.refresh(instance_id, reason="connection_test")
        return {"ok": True, "state": result["snapshot"]["state"], "latency_ms": result["snapshot"]["latency_ms"],
                "provider_id": result["snapshot"]["provider_id"]}

    async def perform_action(self, instance_id: str, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        instance = self.store.get_runtime_instance(instance_id)
        if not instance:
            raise IntegrationError("instance_not_found", "没有找到这个集成实例。", 404)
        if not instance["enabled"]:
            raise IntegrationError("instance_disabled", "这个集成实例已停用。", 409)
        provider = get_provider(instance["provider_id"])
        if action not in provider.actions:
            raise IntegrationError("action_not_supported", "这个服务不支持请求的操作。", 400)
        adapter = ADAPTERS.get(provider.adapter)
        if adapter is None:
            raise IntegrationError("action_not_supported", "这个服务没有可用的操作。", 400)
        try:
            result = await asyncio.to_thread(adapter.action, instance, action, payload or {})
        except IntegrationError as exc:
            await self._emit("integration.action_failed", instance, {"action": action, "error_code": exc.code})
            raise
        await self._emit("integration.action_success", instance, {"action": action, "result": result})
        return result

    async def _poll_one(self, instance_id: str) -> None:
        async with self._poll_semaphore:
            try:
                await self.refresh(instance_id, reason="scheduled_poll")
            except Exception:
                # One integration's failure never stops other integrations.
                return

    def _due_instances(self, now: int) -> list[str]:
        due: list[str] = []
        for item in self.store.list_instances(enabled_only=True):
            visible = self.store.has_visible_viewer(str(item["instance_id"]), now)
            if not visible and not item.get("poll_when_hidden"):
                continue
            state = self.store.get_snapshot(str(item["instance_id"])) or {}
            last_attempt = int(state.get("last_attempt_at") or 0)
            interval = int(item.get("poll_interval") or 60)
            if visible:
                interval = min(interval, LIVELY.get(str(item.get("provider_id")), interval))
            if now - last_attempt >= interval:
                due.append(str(item["instance_id"]))
        return due

    async def _poll_loop(self) -> None:
        while not self._stop.is_set():
            # One failed round (a locked database, say) must not end polling for good.
            try:
                due = await asyncio.to_thread(self._due_instances, int(time.time()))
                if due:
                    await asyncio.gather(*(self._poll_one(instance_id) for instance_id in due), return_exceptions=True)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.loop_guard.failed(exc)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.poll_tick)
            except asyncio.TimeoutError:
                pass

    async def discover_containers(self, engine: Any) -> dict[str, Any]:
        if engine is None:
            raise IntegrationError("docker_engine_unavailable", "Docker 集成不可用。", 503)
        try:
            response = await asyncio.to_thread(engine.list_containers, 200)
        except Exception as exc:
            raise IntegrationError("docker_inventory_unavailable", "无法读取 Docker 容器列表。", 503) from exc
        if not isinstance(response, dict) or not isinstance(response.get("items"), list):
            raise IntegrationError("invalid_docker_inventory", "Docker 引擎返回的容器列表不正确。", 502)

        existing = {str((item.get("settings") or {}).get("container_id")) for item in self.store.list_instances()}
        candidates = []
        for item in response["items"]:
            if not isinstance(item, dict):
                continue
            image = str(item.get("image", item.get("Image", ""))).casefold()
            names = item.get("names") if isinstance(item.get("names"), list) else item.get("Names", [])
            name = str(item.get("name") or item.get("container_name") or (names[0] if names else "")).lstrip("/")
            labels = item.get("labels") if isinstance(item.get("labels"), dict) else item.get("Labels", {})
            provider_id = None
            explicit = labels.get("qnap.monitoring.provider") or labels.get("com.qnap-monitoring.provider") if isinstance(labels, dict) else None
            if isinstance(explicit, str) and explicit in PROVIDER_BY_ID:
                provider_id = explicit
            else:
                provider_id = provider_of(name, image) or ("docker_panel" if "docker-panel" in image else "symedia" if "symedia" in image else "minio" if "minio/minio" in image else "bazarr" if "bazarr" in image else None)
            if not provider_id:
                continue
            ports_raw = item.get("ports", item.get("Ports", []))
            ports = []
            if isinstance(ports_raw, list):
                for port in ports_raw[:30]:
                    if not isinstance(port, dict):
                        continue
                    private_port = port.get("private_port", port.get("PrivatePort"))
                    public_port = port.get("public_port", port.get("PublicPort"))
                    protocol = str(port.get("type", port.get("Type", "tcp"))).lower()
                    ports.append({"private_port": private_port, "public_port": public_port, "protocol": protocol})
            container_id = str(item.get("id", item.get("container_id", item.get("Id", ""))))
            candidates.append({
                "container_id": container_id, "container_name": name, "image": item.get("image", item.get("Image")),
                "provider_id": provider_id, "provider_name": get_provider(provider_id).name,
                "state": item.get("state", item.get("State", "unknown")),
                "status": item.get("status", item.get("Status", "")),
                "ports": ports, "already_configured": container_id in existing,
                "default_port": get_provider(provider_id).default_port,
                "connection_url_required": provider_id != "qnap_local",
                "match_source": "explicit_label" if explicit == provider_id else "image_signature",
            })
        return {"items": candidates, "count": len(candidates), "inventory_truncated": bool(response.get("truncated", False)),
                "inventory_limit": int(response.get("limit", 200)),
                "message": "这些只是建议。创建集成实例前，请确认服务版本、地址和凭据。"}

    def provider_for(self, provider_id: str):
        return get_provider(provider_id)
