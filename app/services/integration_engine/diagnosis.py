"""Tests a connection step by step, so that a failure names the step, a code and a remedy."""
from __future__ import annotations

import ipaddress
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable
from urllib.parse import urlsplit

from app.services import host_network
from app.services.integration_engine.http import IntegrationError, _network_error
from app.services.integration_engine.security import IntegrationSecurityError, guarded_connection

LABELS = {"address": "地址", "name": "域名", "port": "端口", "answer": "服务应答", "key": "密钥或账号", "data": "读取数据"}
KEY_CODES = {"authentication_failed", "credentials_required", "api_key_required", "token_required", "key_has_odd_characters", "two_factor_required"}
# What to try, by the code people see.
HINTS = {
    "CONN_REFUSED": "看一下容器映射到 NAS 的是哪个端口，再确认容器在运行。",
    "CONN_RESET": "端口对的话，试试把 http:// 换成 https://，或者反过来。",
    "TIMEOUT": "从 NAS 本机和面板的容器都试过，这个端口都没有回应。先确认 IP 和端口，再看服务是不是在运行。",
    "NO_ROUTE": "地址要填 NAS 或服务所在机器的局域网 IP。",
    "DNS_FAILED": "把域名换成局域网 IP 试试。",
    "REDIRECT": "服务要求换一个地址访问，常见的是 http:// 要换成 https://。",
    "NOT_API": "确认端口是这个服务自己的，不是别的网页。",
    "NOT_JSON": "确认端口是这个服务自己的，不是别的网页。",
    "NOT_HTTP": "这个端口可能是给别的用途的，换成网页能打开的那个端口。",
    "UNEXPECTED_ANSWER": "确认端口是这个服务自己的。如果没有填错，把错误码发给开发者。",
    "TLS_UNTRUSTED": "打开“接受自签名证书”再试。",
    "TLS_FAILED": "把 https:// 换成 http:// 试试。",
    "HTTP_401": "重新复制一次密钥，前后不要带空格，并确认它没有在服务里被删掉。",
    "HTTP_403": "密钥没有权限，或者服务限制了访问来源的 IP。",
    "HTTP_404": "端口是通的，但上面不是这个服务，或者地址里多写了路径。",
    "HTTP_502": "你填的是反向代理的地址，它后面的服务没有运行。换成服务自己的局域网地址试试。",
    "HTTP_503": "服务正在启动或者太忙，过一会儿再试。",
    "AUTH_FAILED": "重新填一次账号和密码，注意大小写。",
    "KEY_MISSING": "地址是通的，填上密钥或账号就可以连接。",
}


# When the panel cannot leave from the NAS itself, Docker's separate networks are the likely reason.
APART = "面板现在只能从自己的 Docker 网络出去，QTS 会拦住它访问别的容器。请按部署文件加上 privileged: true 和 /proc:/host-proc:ro，然后重新创建容器。"


def hint(code: str) -> str:
    if code in {"TIMEOUT", "NO_ROUTE"} and host_network.state() == "off":
        return APART
    return HINTS.get(code) or ("服务自己出错了，看一下它的日志。" if code.startswith("HTTP_5") else "")


def _port_of(url: str) -> tuple[str, int]:
    parts = urlsplit(url)
    return parts.hostname or "", parts.port or (443 if parts.scheme == "https" else 80)


def reach(url: str, timeout: float = 4.0) -> None:
    """Opens the port and closes it again; says why when that fails."""
    host, port = _port_of(url)
    try:
        guarded_connection((host, port), timeout=timeout).close()
    except IntegrationSecurityError as exc:
        raise IntegrationError(str(exc), "不允许访问设置的服务地址。", 422) from exc
    except OSError as exc:
        raise _network_error(exc) from exc


def _step(key: str, state: str, detail: str = "", started: float | None = None) -> dict[str, Any]:
    return {"key": key, "label": LABELS[key], "state": state, "detail": detail, "ms": None if started is None else int((time.monotonic() - started) * 1000)}


def diagnose(url: str, read: Callable[[], dict[str, Any]], *, ready: bool = True, failure: IntegrationError | None = None) -> dict[str, Any]:
    """`failure` is what a reading just ran into; without it the service is asked here."""
    host, port = _port_of(url)
    steps: list[dict[str, Any]] = [_step("address", "ok", f"{host}:{port}")]
    route, numeric = "", host

    def result(error: IntegrationError | None, data: dict[str, Any] | None = None) -> dict[str, Any]:
        found = {"ok": error is None, "url": url, "steps": steps, "version": str((data or {}).get("version") or "")[:80], "partial": sorted((data or {}).get("partial_errors") or {}), "route": {"same": "nas"}.get(host_network.state()) or (route if route else "")}
        if error is not None:
            found.update(code=error.code, error_code=error.shown, message=str(error), request=error.request, hint=hint(error.shown))
        return found

    try:
        ipaddress.ip_address(host)
    except ValueError:
        started = time.monotonic()
        try:
            address = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)[0][4][0]
        except OSError as exc:
            error = _network_error(exc) if isinstance(exc, socket.gaierror) else IntegrationError("dns_failed", "找不到这个域名对应的地址。")
            steps.append(_step("name", "bad", "", started))
            return result(error)
        steps.append(_step("name", "ok", str(address), started))
        numeric = str(address)
    started = time.monotonic()
    try:
        reach(url)
    except IntegrationError as exc:
        steps.append(_step("port", "bad", str(port), started))
        return result(exc)
    route = host_network.route_of(numeric, port)
    steps.append(_step("port", "ok", str(port), started))
    if not ready and failure is None:
        steps.append(_step("key", "bad"))
        return result(IntegrationError("credentials_required", "还没有填密钥或账号。", 422))
    started = time.monotonic()
    data = None
    if failure is None:
        try:
            data = read()
        except IntegrationError as exc:
            failure = exc
    if failure is None:
        steps += [_step("answer", "ok", "", started), _step("key", "ok"), _step("data", "part" if data.get("partial_errors") else "ok")]
        return result(None, data)
    if failure.code in KEY_CODES:
        steps += [_step("answer", "ok", "", started), _step("key", "bad")]
    else:
        steps.append(_step("answer", "bad", "", started))
    return result(failure)


def better_address(candidates: list[str], read: Callable[[str], dict[str, Any]]) -> dict[str, Any] | None:
    """The first of some likely addresses where the service answers; one that only refuses the key comes second."""
    def attempt(url: str) -> str:
        try:
            reach(url, 1.5)
            read(url)
            return "ok"
        except IntegrationError as exc:
            return "key" if exc.code in KEY_CODES else ""
        except Exception:
            return ""

    if not candidates:
        return None
    with ThreadPoolExecutor(max_workers=min(8, len(candidates))) as pool:
        outcomes = list(pool.map(attempt, candidates))
    for wanted in ("ok", "key"):
        if wanted in outcomes:
            return {"url": candidates[outcomes.index(wanted)], "accepted": wanted == "ok"}
    return None
