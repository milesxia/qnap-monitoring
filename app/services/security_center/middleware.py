"""Request audit and same-origin protection without buffering request bodies."""
from __future__ import annotations

import asyncio
import logging
import os
import re
import uuid
from urllib.parse import urlsplit

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Match

from app.auth.login_guard import _is_trusted, _parse_ip, _trusted_config, _trusted_networks


LOG = logging.getLogger("qnap.security.audit")
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
VISIBILITY_ROUTE = "/api/integrations/instances/{instance_id}/visibility"
UPLOAD_ROUTE = "/api/security/imports/batches/{batch_id}/files"
ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
TARGET_KEYS = (
    "preview_id", "file_id", "batch_id", "instance_id", "container_id", "project_id",
    "task_id", "job_id", "volume_id", "network_id", "channel_id", "rule_id",
    "user_id", "group_id", "card_id", "schedule_id", "operation_id", "backup_id", "id",
)


def actor_for_user(user: dict) -> str:
    """Use a persistent account identifier; a role is never an account identity."""
    for key in ("id", "user_id"):
        value = user.get(key)
        if value is not None and str(value):
            text = str(value)
            if len(text) <= 128 and not any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
                return "user:" + text
    username = user.get("username")
    if isinstance(username, str) and username and len(username) <= 128:
        if not any(ord(ch) < 32 or ord(ch) == 127 for ch in username):
            return "username:" + username
    raise ValueError("account_identity_unavailable")


def normalize_origin(value: str) -> str:
    if not isinstance(value, str) or not value or value != value.strip() or value == "null":
        raise ValueError("invalid_origin")
    if len(value) > 2048 or any(ord(c) <= 32 or ord(c) == 127 for c in value) or "\\" in value:
        raise ValueError("invalid_origin")
    try:
        parsed = urlsplit(value)
        port = parsed.port
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("invalid_origin")
        if parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment:
            raise ValueError("invalid_origin")
        if parsed.path not in {"", "/"} or port == 0:
            raise ValueError("invalid_origin")
        host = parsed.hostname.encode("idna").decode("ascii").lower().rstrip(".")
        if not host or "%" in host or not re.fullmatch(r"[a-z0-9_.:-]+", host):
            raise ValueError("invalid_origin")
        authority = "[" + host + "]" if ":" in host else host
        if port is not None and port != (443 if parsed.scheme == "https" else 80):
            authority += ":" + str(port)
        return parsed.scheme + "://" + authority
    except (UnicodeError, ValueError) as exc:
        raise ValueError("invalid_origin") from exc


def configured_origins(value: str) -> tuple[frozenset[str], bool]:
    """A malformed deployment setting blocks writes, while monitoring can load."""
    if not value.strip():
        return frozenset(), False
    parts = value.split(",")
    if len(parts) > 32:
        return frozenset(), True
    try:
        return frozenset(normalize_origin(part.strip()) for part in parts), False
    except ValueError:
        return frozenset(), True


def _headers(scope, name: bytes) -> list[str]:
    return [value.decode("latin-1") for key, value in scope.get("headers", []) if key.lower() == name]


ORIGIN_SETTINGS = ("QNAP_ALLOWED_ORIGINS", "QNAP_SECURITY_ALLOWED_ORIGINS")


def allowed_origins_from_env(environ=None) -> tuple[frozenset[str], bool]:
    """Extra origins the panel is reached from, e.g. a reverse proxy's HTTPS address."""
    environ = os.environ if environ is None else environ
    combined, malformed = set(), False
    for name in ORIGIN_SETTINGS:
        origins, invalid = configured_origins(environ.get(name, ""))
        combined |= origins
        malformed = malformed or invalid
    return frozenset(combined), malformed


def _first_value(values: list[str]) -> str:
    return values[0].split(",")[0].strip() if values else ""


def own_origins(scope) -> set[str]:
    """Origins this request was addressed to: the Host header, plus what a trusted
    reverse proxy reports (X-Forwarded-Proto / -Host / -Port) about the browser's address."""
    hosts = _headers(scope, b"host")
    found = set()
    if len(hosts) != 1:
        return found
    scheme = {"ws": "http", "wss": "https"}.get(str(scope.get("scheme", "http")), str(scope.get("scheme", "http")))
    try:
        found.add(normalize_origin(scheme + "://" + hosts[0]))
    except ValueError:
        pass
    client = scope.get("client") or ("", 0)
    peer = _parse_ip(str(client[0] or ""))
    if not _is_trusted(peer, _trusted_networks(_trusted_config())):
        return found
    proto = _first_value(_headers(scope, b"x-forwarded-proto")).lower()
    host = _first_value(_headers(scope, b"x-forwarded-host")) or hosts[0]
    port = _first_value(_headers(scope, b"x-forwarded-port"))
    if port.isdigit() and not host.endswith("]") and ":" not in host:
        host = host + ":" + port
    # Without X-Forwarded-Proto the proxy may still have served HTTPS.
    for candidate in ([proto] if proto in {"http", "https"} else ["http", "https"]):
        try:
            found.add(normalize_origin(candidate + "://" + host))
        except ValueError:
            pass
    return found


def origin_check(scope, allowed=frozenset()) -> tuple[str | None, str]:
    """Decide whether a state-changing browser request comes from the panel itself.

    Browsers label every request with Sec-Fetch-Site, which pages cannot forge.
    "same-origin" is trusted as is, so the check keeps working behind a reverse
    proxy that changes the Host header or terminates HTTPS. Browsers too old to
    send it fall back to comparing Origin with the request's own address.
    Returns (error code or None, the rejected origin for the message).
    """
    origins = _headers(scope, b"origin")
    sites = _headers(scope, b"sec-fetch-site")
    if len(origins) > 1 or len(sites) > 1 or len(_headers(scope, b"host")) != 1:
        return "origin_rejected", ""
    origin = None
    if origins:
        try:
            origin = normalize_origin(origins[0])
        except ValueError:
            return "origin_rejected", origins[0][:200]
    if origin is not None and origin in allowed:
        return None, ""
    if sites:
        if sites[0].strip().lower() in {"same-origin", "none"}:
            return None, ""
        # cross-site, or a sibling origin, which is not the same origin.
        return "origin_rejected", origin or ""
    if origin is None or origin in own_origins(scope):
        return None, ""
    return "origin_rejected", origin


def _route(owner, scope) -> tuple[str, dict]:
    current = scope.get("route")
    path = getattr(current, "path", None)
    if isinstance(path, str) and path.startswith("/api/") and "{path:path}" not in path:
        return path, scope.get("path_params", {})
    for route in getattr(owner, "routes", ()):
        try:
            matched, child = route.matches(scope)
        except Exception:
            continue
        if matched is Match.FULL:
            path = getattr(route, "path", None)
            if isinstance(path, str) and path.startswith("/api/") and "{path:path}" not in path:
                return path, child.get("path_params", {})
    return "/api/unmatched", {}


def _safe_id(value) -> str:
    text = str(value) if value is not None else ""
    return text if ID_PATTERN.fullmatch(text) else ""


def _route_metadata(owner, scope):
    template, params = _route(owner, scope)
    node = _safe_id(params.get("node_id") or params.get("node")) or "local"
    target = ""
    for key in TARGET_KEYS:
        value = _safe_id(params.get(key))
        if value:
            target = key + ":" + value
            break
    return template, node, target


class SecurityAuditMiddleware:
    def __init__(self, app, *, owner, allowed_origins=(), origin_configuration_error=False):
        self.app = app
        self.owner = owner
        self.allowed_origins = frozenset(allowed_origins)
        self.origin_configuration_error = bool(origin_configuration_error)

    def _origin_error(self, scope) -> tuple[str | None, str]:
        if self.origin_configuration_error:
            return "origin_configuration_invalid", ""
        return origin_check(scope, self.allowed_origins)

    def _identity(self, scope) -> tuple[str, str]:
        request = Request(scope)
        token = request.cookies.get("qnap_session")
        if not token:
            return "anonymous", "anonymous"
        db = getattr(self.owner.state, "app_db", None)
        if db is None:
            raise RuntimeError("identity_store_unavailable")
        user = db.user_from_session(token)
        if not user:
            return "anonymous", "anonymous"
        actor = actor_for_user(user)
        role = user.get("role")
        return actor, role if role in {"viewer", "operator", "admin"} else "unknown"

    @staticmethod
    async def _error(scope, receive, send, code: str, message: str, status: int):
        response = JSONResponse(status_code=status, content={"detail": {"code": code, "message": message}})
        await response(scope, receive, send)

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or not scope.get("path", "").startswith("/api/"):
            await self.app(scope, receive, send)
            return
        request_id = str(uuid.uuid4())
        scope.setdefault("state", {})["request_id"] = request_id
        method = str(scope.get("method", "GET")).upper()
        mutating = method not in SAFE_METHODS
        first_template, first_node, first_target = _route_metadata(self.owner, scope)
        audit_required = mutating and not (method == "POST" and first_template == VISIBILITY_ROUTE)
        status = 500
        response_started = False

        async def identified_send(message):
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                status = int(message["status"])
                response_started = True
                message = dict(message)
                message["headers"] = [(k, v) for k, v in message.get("headers", ()) if k.lower() != b"x-request-id"] + [(b"x-request-id", request_id.encode("ascii"))]
            await send(message)

        if not mutating:
            await self.app(scope, receive, identified_send)
            return
        center = getattr(self.owner.state, "security_center", None)
        store = getattr(center, "store", None)
        if audit_required and store is None:
            await self._error(scope, receive, identified_send, "audit_unavailable", "Security audit storage is unavailable; this operation was not started", 503)
            return
        actor, role = "anonymous", "anonymous"
        if audit_required:
            try:
                actor, role = await asyncio.to_thread(self._identity, scope)
                await asyncio.to_thread(store.audit, actor=actor, role=role, node=first_node,
                                        action=method + " " + first_template, target=first_target,
                                        request_id=request_id, result="started", detail={"method": method, "scope": "http_request"})
            except Exception:
                self.owner.state.security_audit_last_error = "audit_start_failed"
                LOG.error("security_audit_start_failed request_id=%s", request_id)
                await self._error(scope, receive, identified_send, "audit_unavailable", "Security audit could not begin; this operation was not started", 503)
                return
        denied_code, denied_origin = self._origin_error(scope)
        interrupted = False
        body_limit = (20 if first_template == UPLOAD_ROUTE else 2) * 1024 * 1024
        enforce_body_limit = scope.get("path", "").startswith("/api/security/")
        bytes_received = 0

        async def limited_receive():
            nonlocal bytes_received
            message = await receive()
            if enforce_body_limit and message.get("type") == "http.request":
                bytes_received += len(message.get("body", b""))
                if bytes_received > body_limit:
                    raise HTTPException(status_code=413)
            return message

        try:
            if denied_code == "origin_rejected":
                shown = denied_origin or "未知来源"
                await self._error(scope, receive, identified_send, denied_code,
                                  f"请求来源 {shown} 不被允许。如果这是你打开面板的地址，请在 docker-compose.yml 里设置 QNAP_ALLOWED_ORIGINS: {shown}",
                                  403)
                return
            if denied_code:
                await self._error(scope, receive, identified_send, denied_code,
                                  "QNAP_ALLOWED_ORIGINS 的格式不正确，请填写完整地址，例如 https://nas.example.com，多个用逗号分隔", 503)
                return
            lengths = _headers(scope, b"content-length") if enforce_body_limit else []
            if lengths:
                try:
                    declared_size = int(lengths[0]) if len(lengths) == 1 else -1
                except ValueError:
                    declared_size = -1
                if declared_size < 0:
                    await self._error(scope, receive, identified_send, "invalid_content_length", "The request size header is invalid", 400)
                    return
                if declared_size > body_limit:
                    await self._error(scope, receive, identified_send, "request_too_large", "The request exceeds this endpoint's size limit", 413)
                    return
            await self.app(scope, limited_receive, identified_send)
        except BaseException:
            interrupted = True
            raise
        finally:
            if audit_required:
                template, node, target = _route_metadata(self.owner, scope)
                if interrupted:
                    result = "interrupted" if isinstance(status, int) and response_started else "failed"
                elif status == 202:
                    result = "accepted"
                elif 200 <= status < 300:
                    result = "http_success"
                elif status in {401, 403}:
                    result = "denied"
                elif 400 <= status < 500:
                    result = "rejected"
                else:
                    result = "failed"
                detail = {"http_status": status, "method": method, "scope": "http_request"}
                if denied_code:
                    detail["error_code"] = denied_code
                try:
                    await asyncio.shield(asyncio.to_thread(store.audit, actor=actor, role=role, node=node,
                                                          action=method + " " + template, target=target,
                                                          request_id=request_id, result=result, detail=detail))
                except BaseException:
                    self.owner.state.security_audit_last_error = "audit_finalize_failed"
                    # An already executed operation cannot be undone by an audit
                    # failure. Preserve a safe diagnostic without its payload.
                    LOG.error("security_audit_finalize_failed request_id=%s", request_id)
