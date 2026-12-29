"""Network settings for the panel's own calls to the internet.

* An optional HTTP proxy for Telegram, the version check and mirror speed tests.
  Image pulls are made by the Docker daemon, not by the panel, so the proxy does
  not apply to them; registry mirrors are the way to speed those up.
* The mirror mode for Docker Hub pulls made by the panel (updates and the pull
  bar): ``native`` pulls directly unless a container picks a mirror,
  ``fallback`` retries through the default mirror when a direct pull fails, and
  ``force`` always uses the default mirror.

The proxy URL may hold a user name and password, so it is stored encrypted.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit

from app.services import host_network

SCOPES = ("telegram", "update_check", "mirror_probe")
MIRROR_MODES = ("native", "fallback", "force")
SETTING_KEY = "network_settings"
TEST_URL = "https://hub.docker.com/v2/repositories/milesxia/qnap-monitoring/tags?page_size=1"


class NetworkSettingsError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


_lock = threading.Lock()
_store: Any = None
_box: Any = None
_cache: dict[str, Any] | None = None


def configure(app_db: Any, data_dir: Any) -> None:
    global _store, _box, _cache
    from app.services.integration_engine.security import SecretBox
    with _lock:
        _store = app_db
        _box = SecretBox(data_dir)
        _cache = None


def _default() -> dict[str, Any]:
    return {"proxy_url": "", "scopes": list(SCOPES), "mirror_mode": "native", "default_mirror_id": ""}


def _load() -> dict[str, Any]:
    global _cache
    with _lock:
        if _cache is not None:
            return dict(_cache)
        value = _default()
        if _store is not None:
            try:
                raw = json.loads(_store.get_setting(SETTING_KEY, "") or "{}")
            except ValueError:
                raw = {}
            if isinstance(raw, dict):
                for key in ("scopes", "mirror_mode", "default_mirror_id"):
                    if key in raw:
                        value[key] = raw[key]
                if raw.get("proxy") and _box is not None:
                    try:
                        value["proxy_url"] = str(_box.decrypt(raw["proxy"]).get("url", ""))
                    except Exception:
                        value["proxy_url"] = ""
        _cache = dict(value)
        return value


def normalize_proxy_url(value: str) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    if len(raw) > 512:
        raise NetworkSettingsError("invalid_proxy_url", "代理地址太长")
    parts = urlsplit(raw if "://" in raw else f"http://{raw}")
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise NetworkSettingsError("invalid_proxy_url", "代理地址要写成 http://地址:端口，暂不支持 SOCKS")
    if parts.path not in {"", "/"} or parts.query or parts.fragment:
        raise NetworkSettingsError("invalid_proxy_url", "代理地址只能包含协议、账号、地址和端口")
    try:
        port = parts.port
    except ValueError as exc:
        raise NetworkSettingsError("invalid_proxy_url", "代理端口不正确") from exc
    netloc = parts.hostname if ":" not in parts.hostname else f"[{parts.hostname}]"
    if port:
        netloc = f"{netloc}:{port}"
    if parts.username:
        credentials = quote(parts.username, safe="")
        if parts.password:
            credentials += ":" + quote(parts.password, safe="")
        netloc = f"{credentials}@{netloc}"
    return urlunsplit((parts.scheme, netloc, "", "", ""))


def masked(url: str) -> str:
    if not url:
        return ""
    parts = urlsplit(url)
    if not parts.username:
        return url
    host = parts.netloc.rsplit("@", 1)[1]
    return urlunsplit((parts.scheme, f"{parts.username}:***@{host}" if parts.password else f"{parts.username}@{host}", "", "", ""))


def public_settings() -> dict[str, Any]:
    value = _load()
    return {
        "proxy_url": masked(value["proxy_url"]),
        "proxy_configured": bool(value["proxy_url"]),
        "proxy_has_password": bool(value["proxy_url"] and urlsplit(value["proxy_url"]).password),
        "scopes": [item for item in value["scopes"] if item in SCOPES],
        "mirror_mode": value["mirror_mode"] if value["mirror_mode"] in MIRROR_MODES else "native",
        "default_mirror_id": value["default_mirror_id"] or "",
        "available_scopes": list(SCOPES),
    }


def save(*, proxy_url: str | None, keep_proxy: bool, scopes: list[str], mirror_mode: str, default_mirror_id: str, mirror_exists=None) -> dict[str, Any]:
    global _cache
    if _store is None or _box is None:
        raise NetworkSettingsError("settings_unavailable", "设置还没有准备好，请稍后再试")
    current = _load()
    url = current["proxy_url"] if keep_proxy else normalize_proxy_url(proxy_url or "")
    clean_scopes = [item for item in SCOPES if item in set(scopes or [])]
    if mirror_mode not in MIRROR_MODES:
        raise NetworkSettingsError("invalid_mirror_mode", "镜像源模式不正确")
    mirror_id = str(default_mirror_id or "").strip()[:80]
    if mirror_mode != "native" and not mirror_id:
        raise NetworkSettingsError("default_mirror_required", "“失败兜底”和“强制使用”需要先选一个默认加速源")
    if mirror_id and mirror_exists is not None and not mirror_exists(mirror_id):
        raise NetworkSettingsError("mirror_not_found", "选择的加速源不存在")
    stored = {"scopes": clean_scopes, "mirror_mode": mirror_mode, "default_mirror_id": mirror_id}
    if url:
        stored["proxy"] = _box.encrypt({"url": url})
    with _lock:
        _store.set_setting(SETTING_KEY, json.dumps(stored, separators=(",", ":")))
        _cache = None
    return public_settings()


def proxy_for(scope: str) -> str:
    value = _load()
    return value["proxy_url"] if value["proxy_url"] and scope in value["scopes"] else ""


def handler(scope: str) -> urllib.request.ProxyHandler:
    """The proxy handler for one kind of outbound call. Without a configured
    proxy, urllib's usual environment variables (HTTP_PROXY…) still apply."""
    url = proxy_for(scope)
    return urllib.request.ProxyHandler({"http": url, "https": url}) if url else urllib.request.ProxyHandler()


def mirror_policy() -> tuple[str, str]:
    value = _load()
    mode = value["mirror_mode"] if value["mirror_mode"] in MIRROR_MODES else "native"
    return mode, value["default_mirror_id"] or ""


def test_proxy(url: str | None = None, timeout: float = 8.0) -> dict[str, Any]:
    target = normalize_proxy_url(url) if url else _load()["proxy_url"]
    if not target:
        raise NetworkSettingsError("proxy_not_configured", "还没有填写代理地址")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": target, "https": target}), *host_network.handlers())
    request = urllib.request.Request(TEST_URL, headers={"User-Agent": "qnap-monitoring-proxy-test"})
    started = time.monotonic()
    try:
        with opener.open(request, timeout=timeout) as response:
            status = int(response.status)
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
    except Exception as exc:
        reason = getattr(exc, "reason", exc)
        return {"ok": False, "latency_ms": round((time.monotonic() - started) * 1000), "error": type(reason).__name__}
    return {"ok": status < 500 and status != 407, "status": status, "latency_ms": round((time.monotonic() - started) * 1000), "error": "proxy_auth_required" if status == 407 else None}
