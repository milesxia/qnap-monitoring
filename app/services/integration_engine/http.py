from __future__ import annotations

import base64
import errno
import http.client
import json
import math
import re
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request
import zlib
import xml.etree.ElementTree as ET
from http.cookiejar import CookieJar
from typing import Any

from app.services.integration_engine.security import (
    IntegrationSecurityError, guarded_connection, safe_path, validate_request_url,
)


# The code people see and can pass on, where it differs from the internal one.
SHOWN_CODES = {
    "connection_refused": "CONN_REFUSED", "connection_reset": "CONN_RESET", "no_route": "NO_ROUTE", "dns_failed": "DNS_FAILED", "upstream_timeout": "TIMEOUT",
    "upstream_unreachable": "UNREACHABLE", "upstream_redirect_rejected": "REDIRECT", "web_page_answer": "NOT_API", "invalid_upstream_json": "NOT_JSON", "invalid_upstream_xml": "NOT_XML",
    "not_http": "NOT_HTTP", "upstream_response_too_large": "TOO_LARGE", "authentication_failed": "AUTH_FAILED", "credentials_required": "KEY_MISSING", "api_key_required": "KEY_MISSING",
    "token_required": "KEY_MISSING", "key_has_odd_characters": "KEY_CHARACTERS", "adapter_internal_error": "INTERNAL_ERROR",
}


class IntegrationError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int = 502, upstream_status: int | None = None, request: str = ""):
        super().__init__(message)
        self.code = code
        self.status_code = status_code
        self.upstream_status = upstream_status  # what the service itself answered
        self.request = request  # what it was asked, without the query: that can hold a key

    @property
    def shown(self) -> str:
        return f"HTTP_{self.upstream_status}" if self.upstream_status else SHOWN_CODES.get(self.code, self.code.upper())


def shown_code(code: str | None) -> str:
    return SHOWN_CODES.get(code, str(code).upper()) if code else ""


def _network_error(reason: Any) -> IntegrationError:
    """Why no connection came about, told apart: each has its own remedy."""
    number = getattr(reason, "errno", None)
    if isinstance(reason, TimeoutError) or number == errno.ETIMEDOUT:
        return IntegrationError("upstream_timeout", "等了很久没有回应。")
    if isinstance(reason, socket.gaierror):
        return IntegrationError("dns_failed", "找不到这个域名对应的地址。")
    if isinstance(reason, ConnectionRefusedError):
        return IntegrationError("connection_refused", "这个端口上没有服务在回应。")
    if number in {errno.EHOSTUNREACH, errno.ENETUNREACH, errno.EHOSTDOWN, errno.ENETDOWN}:
        return IntegrationError("no_route", "面板到不了这个地址所在的网络。")
    if isinstance(reason, (ConnectionResetError, BrokenPipeError, http.client.RemoteDisconnected)):
        return IntegrationError("connection_reset", "服务一收到请求就断开了连接。")
    return IntegrationError("upstream_unreachable", "连不上设置的服务。")


def _plain(body: bytes, encoding: str | None, max_bytes: int) -> bytes:
    """Some proxies compress although nobody asked for it."""
    if (encoding or "").strip().lower() not in {"gzip", "x-gzip", "deflate"}:
        return body
    try:
        reader = zlib.decompressobj(47)
        found = reader.decompress(body, max_bytes + 1)
    except zlib.error as exc:
        raise IntegrationError("invalid_upstream_json", "服务返回的数据读不懂。") from exc
    if len(found) > max_bytes:
        raise IntegrationError("upstream_response_too_large", "服务的响应超过设置的大小上限。")
    return found


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def join_url(base_url: str, path: str) -> str:
    safe = safe_path(path)
    return base_url.rstrip("/") + safe


class GuardedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = guarded_connection


class GuardedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = guarded_connection


class GuardedHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(GuardedHTTPConnection, req)


class GuardedHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, verify_tls: bool):
        context = ssl.create_default_context() if verify_tls else ssl._create_unverified_context()
        context.set_alpn_protocols(["http/1.1"])
        super().__init__(context=context)

    def https_open(self, req):
        return self.do_open(GuardedHTTPSConnection, req, context=self._context)


def _opener(verify_tls: bool = True, cookie_jar: CookieJar | None = None):
    handlers: list[Any] = [urllib.request.ProxyHandler({}), NoRedirect(),
                          GuardedHTTPHandler(), GuardedHTTPSHandler(verify_tls)]
    if cookie_jar is not None:
        handlers.append(urllib.request.HTTPCookieProcessor(cookie_jar))
    return urllib.request.build_opener(*handlers)


def request_bytes(url: str, *, method: str = "GET", **options: Any) -> tuple[int, dict[str, str], bytes]:
    try:
        return _request_bytes(url, method=method, **options)
    except IntegrationError as exc:
        exc.request = exc.request or f"{method.upper()} {urllib.parse.urlsplit(url).path or '/'}"
        raise


def _request_bytes(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    data: bytes | None = None,
    timeout: float = 8.0,
    verify_tls: bool = True,
    max_bytes: int = 1_500_000,
    cookie_jar: CookieJar | None = None,
    accepted_statuses: set[int] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    try:
        validate_request_url(url)
        request = urllib.request.Request(url, data=data, headers=headers or {}, method=method.upper())
        with _opener(verify_tls, cookie_jar).open(request, timeout=max(2.0, min(float(timeout), 60.0))) as response:
            body = response.read(max_bytes + 1)
            if len(body) > max_bytes:
                raise IntegrationError("upstream_response_too_large", "服务的响应超过设置的大小上限。")
            return int(response.status), dict(response.headers.items()), _plain(body, response.headers.get("Content-Encoding"), max_bytes)
    except urllib.error.HTTPError as exc:
        if accepted_statuses and exc.code in accepted_statuses:
            body = exc.read(max_bytes + 1)
            if len(body) > max_bytes:
                raise IntegrationError("upstream_response_too_large", "服务的响应超过设置的大小上限。") from exc
            return int(exc.code), dict(exc.headers.items()), body
        if exc.code in {301, 302, 303, 307, 308}:
            raise IntegrationError("upstream_redirect_rejected", "服务要求跳转，面板不跟随跳转。") from exc
        raise IntegrationError("upstream_http_error", f"服务返回了 HTTP {exc.code}。", upstream_status=int(exc.code)) from exc
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", None)
        if isinstance(reason, ssl.SSLCertVerificationError):
            raise IntegrationError("tls_untrusted", "服务的证书不受信任。如果是自己签发的证书，请打开“接受自签名证书”。") from exc
        if isinstance(reason, ssl.SSLError):
            raise IntegrationError("tls_failed", "加密连接失败。这个端口可能要用 http:// 开头。") from exc
        raise _network_error(reason) from exc
    except IntegrationError:
        raise
    except (ConnectionError, TimeoutError) as exc:
        raise _network_error(exc) from exc
    except http.client.HTTPException as exc:
        raise IntegrationError("not_http", "这个端口有回应，但不是网页服务。") from exc
    except UnicodeEncodeError as exc:
        raise IntegrationError("key_has_odd_characters", "密钥里有中文或特殊符号，请重新复制一次。", 422) from exc
    except IntegrationSecurityError as exc:
        raise IntegrationError(str(exc), "不允许访问设置的服务地址。", 422) from exc
    except Exception as exc:
        raise IntegrationError("upstream_request_failed", "服务请求失败。") from exc


def request_json(base_url: str, path: str, *, method: str = "GET", headers: dict[str, str] | None = None,
                 data: Any = None, timeout: float = 8.0, verify_tls: bool = True, max_bytes: int = 1_500_000,
                 query: dict[str, Any] | None = None) -> Any:
    url = join_url(base_url, path)
    if query:
        separator = "&" if "?" in url else "?"
        url += separator + urllib.parse.urlencode(query, doseq=True)
    body = None
    request_headers = {"Accept": "application/json", "User-Agent": "QNAP-Monitoring/11 T07.1"}
    request_headers.update(headers or {})
    if data is not None:
        body = json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode()
        request_headers.setdefault("Content-Type", "application/json")
    _, _, raw = request_bytes(url, method=method, headers=request_headers, data=body, timeout=timeout,
                              verify_tls=verify_tls, max_bytes=max_bytes)
    if not raw:
        return {}
    try:
        return json.loads(raw.decode("utf-8-sig", errors="strict"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        asked = f"{method.upper()} {urllib.parse.urlsplit(url).path}"
        if raw.lstrip()[:1] == b"<":
            raise IntegrationError("web_page_answer", "这个地址返回的是网页，不是数据接口，端口或路径可能不对。", request=asked) from exc
        raise IntegrationError("invalid_upstream_json", "服务返回的 JSON 不正确。", request=asked) from exc


def request_text(base_url: str, path: str, *, headers: dict[str, str] | None = None, timeout: float = 8.0,
                 verify_tls: bool = True, max_bytes: int = 1_500_000, query: dict[str, Any] | None = None) -> str:
    url = join_url(base_url, path)
    if query:
        separator = "&" if "?" in url else "?"
        url += separator + urllib.parse.urlencode(query, doseq=True)
    request_headers = {"Accept": "text/plain, application/xml, */*", "User-Agent": "QNAP-Monitoring/11 T07.1"}
    request_headers.update(headers or {})
    _, _, raw = request_bytes(url, headers=request_headers, timeout=timeout, verify_tls=verify_tls, max_bytes=max_bytes)
    return raw.decode("utf-8", errors="replace")


def basic_auth(username: str, password: str) -> str:
    token = base64.b64encode(f"{username}:{password}".encode()).decode()
    return "Basic " + token


def parse_xml(raw: str) -> ET.Element:
    try:
        return ET.fromstring(raw)
    except ET.ParseError as exc:
        raise IntegrationError("invalid_upstream_xml", "服务返回的 XML 不正确。") from exc


def bounded_list(value: Any, limit: int = 100) -> list[Any]:
    if isinstance(value, list):
        return value[:limit]
    if isinstance(value, dict):
        return list(value.values())[:limit]
    return []


def safe_json(value: Any, depth: int = 0) -> Any:
    if depth > 8:
        return "[depth-limited]"
    if isinstance(value, dict):
        result = {}
        for key, item in list(value.items())[:200]:
            key_text = str(key)[:100]
            if re.search(r"(?i)(token|api[_-]?key|password|passphrase|secret|authorization|cookie|credential|auth[_-]?sid|private[_-]?key|access[_-]?key|^(?:sid|pwd|session[_-]?id|session[_-]?key)$)", key_text):
                continue
            result[key_text] = safe_json(item, depth + 1)
        return result
    if isinstance(value, list):
        return [safe_json(v, depth + 1) for v in value[:200]]
    if isinstance(value, str):
        text = re.sub(r"(?i)([?&](?:token|api_key|apikey|password|pwd|access_token|sid|authsid|qtoken|sessionid|session_id|secret)=)[^&#\s]+", r"\1[redacted]", value)
        text = re.sub(r"(?i)(https?://)[^/@\s]+:[^/@\s]+@", r"\1[redacted]@", text)
        return text[:2000]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:500]
