from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
from typing import Any

from .store import RemoteNodeError


def canonical_body(raw: bytes) -> bytes:
    if len(raw) > 1_000_000:
        raise RemoteNodeError("agent_request_too_large", "Agent request exceeded the 1 MiB limit", 413)
    return raw


def signing_text(timestamp: str, nonce: str, method: str, path: str, body: bytes) -> bytes:
    digest = hashlib.sha256(body).hexdigest()
    return "\n".join((timestamp, nonce, method.upper(), path, digest)).encode("utf-8")


def sign(secret: str, timestamp: str, nonce: str, method: str, path: str, body: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), signing_text(timestamp, nonce, method, path, body), hashlib.sha256).hexdigest()


def verify(secret: str, signature: str, timestamp: str, nonce: str, method: str, path: str, body: bytes) -> bool:
    try:
        issued = int(timestamp)
    except (TypeError, ValueError):
        return False
    if abs(int(time.time()) - issued) > 90:
        return False
    if not nonce or len(nonce) < 16 or len(nonce) > 128 or len(signature) != 64:
        return False
    expected = sign(secret, timestamp, nonce, method, path, body)
    return secrets.compare_digest(expected, signature.lower())


def redact_text(value: str, max_length: int = 2000) -> str:
    import re
    text = str(value)
    text = re.sub(r"(?i)\b(password|passwd|token|secret|api[_-]?key|client[_-]?secret|authorization|cookie|private[_-]?key)\b(\s*[:=]\s*)([^\s,;]+)", r"\1\2[REDACTED]", text)
    text = re.sub(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*", "Bearer [REDACTED]", text)
    text = re.sub(r"(?i)(https?://)[^/@\s:]+:[^/@\s]+@", r"\1[REDACTED]@", text)
    return text[:max(1, min(int(max_length), 600000))]


def safe_agent_payload(value: Any, *, max_depth: int = 5, parent_key: str = ""):
    if max_depth <= 0:
        return "[depth-limit]"
    if isinstance(value, dict):
        out = {}
        for key, item in list(value.items())[:200]:
            name = str(key)[:80]
            folded = name.casefold()
            if any(x in folded for x in ("password", "token", "secret", "private_key", "authorization", "cookie", "credential")):
                continue
            out[name] = safe_agent_payload(item, max_depth=max_depth - 1, parent_key=folded)
        return out
    if isinstance(value, list):
        items = []
        for item in value[:200]:
            if parent_key in {"env", "environment", "configenv"} and isinstance(item, str) and "=" in item:
                key, raw = item.split("=", 1)
                if any(x in key.casefold() for x in ("password", "token", "secret", "api_key", "apikey", "auth", "credential", "private_key")):
                    items.append(key[:100] + "=[REDACTED]")
                    continue
            items.append(safe_agent_payload(item, max_depth=max_depth - 1, parent_key=parent_key))
        return items
    if isinstance(value, str):
        limit = 512_000 if parent_key in {"logs", "stdout", "stderr"} else 2000
        return redact_text(value, max_length=limit)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return redact_text(str(value))


def validate_job(job_type: str, payload: dict) -> dict:
    allowed = {
        "docker.info", "docker.list", "docker.stats", "docker.inspect", "docker.logs", "docker.action",
        "compose.list", "compose.action",
    }
    if job_type not in allowed:
        raise RemoteNodeError("agent_job_type_unsupported", "The requested Agent operation is not supported", 422)
    data = payload if isinstance(payload, dict) else {}
    if job_type == "docker.inspect" or job_type == "docker.logs":
        identifier = str(data.get("container") or "")
        if not identifier or len(identifier) > 128 or not __import__("re").fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", identifier):
            raise RemoteNodeError("agent_container_invalid", "The container identifier is invalid", 422)
        data = {"container": identifier}
        if job_type == "docker.logs":
            try:
                tail = int(payload.get("tail", 200))
            except (TypeError, ValueError):
                tail = 200
            data["tail"] = max(1, min(tail, 1000))
    elif job_type == "docker.action":
        action = str(data.get("action") or "")
        identifier = str(data.get("container") or "")
        if action not in {"start", "stop", "restart", "pause", "unpause"}:
            raise RemoteNodeError("agent_action_invalid", "The Docker action is not allowed", 422)
        if not identifier or not __import__("re").fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", identifier):
            raise RemoteNodeError("agent_container_invalid", "The container identifier is invalid", 422)
        data = {"action": action, "container": identifier}
    elif job_type == "compose.action":
        action = str(data.get("action") or "")
        compose_file = str(data.get("compose_file") or "")
        if action not in {"up", "down", "restart", "pull"}:
            raise RemoteNodeError("agent_compose_action_invalid", "The Compose action is not allowed", 422)
        if not compose_file.startswith("/") or ".." in compose_file.split("/") or "\\" in compose_file:
            raise RemoteNodeError("agent_compose_path_invalid", "The Compose file path is invalid", 422)
        data = {"action": action, "compose_file": compose_file}
    return data
