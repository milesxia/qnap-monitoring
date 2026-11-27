from __future__ import annotations

import ipaddress
import os
import re
import socket
import stat
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from cryptography.fernet import Fernet, InvalidToken


class IntegrationSecurityError(ValueError):
    pass


class SecretBox:
    def __init__(self, data_dir: str | Path):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.key_path = self.data_dir / "integrations.key"
        self.fernet = Fernet(self._load_key())

    def _load_key(self) -> bytes:
        def read_existing() -> bytes:
            fd = os.open(self.key_path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
                    raise RuntimeError("integration_key_permissions_invalid")
                key = os.read(fd, 4096)
                Fernet(key)
                return key
            finally:
                os.close(fd)

        if self.key_path.is_symlink():
            raise RuntimeError("integration_key_symlink_rejected")
        try:
            return read_existing()
        except FileNotFoundError:
            pass
        # Publish only a fully written key. Concurrent creators then read the
        # same file; an existing ciphertext key is never replaced.
        key = Fernet.generate_key()
        fd, temporary = tempfile.mkstemp(prefix=".integrations-key-", dir=self.data_dir)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(key)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.link(temporary, self.key_path, follow_symlinks=False)
            except FileExistsError:
                return read_existing()
            return key
        finally:
            Path(temporary).unlink(missing_ok=True)

    def encrypt(self, value: dict) -> str:
        import json
        return self.fernet.encrypt(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode()).decode()

    def decrypt(self, value: str) -> dict:
        import json
        try:
            result = json.loads(self.fernet.decrypt(value.encode()).decode())
        except (InvalidToken, ValueError, json.JSONDecodeError) as exc:
            raise RuntimeError("integration_secret_unavailable") from exc
        return result if isinstance(result, dict) else {}


def validate_target_host(host: str) -> str:
    try:
        normalized = host.encode("idna").decode("ascii").rstrip(".").lower()
    except UnicodeError as exc:
        raise IntegrationSecurityError("invalid_base_url_host") from exc
    if not normalized or len(normalized) > 253 or not re.fullmatch(r"[a-z0-9_.:-]+", normalized):
        raise IntegrationSecurityError("invalid_base_url_host")
    if normalized in {"metadata.google.internal", "metadata", "instance-data"}:
        raise IntegrationSecurityError("metadata_endpoint_rejected")
    try:
        address = ipaddress.ip_address(normalized)
    except ValueError:
        return normalized
    validate_target_address(address)
    return normalized


def validate_target_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> None:
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    if address.is_link_local:
        raise IntegrationSecurityError("link_local_endpoint_rejected")
    if address.is_unspecified or address.is_multicast or str(address) == "255.255.255.255":
        raise IntegrationSecurityError("non_unicast_endpoint_rejected")
    # Alibaba's instance metadata address is not in the link-local block.
    if str(address) == "100.100.100.200":
        raise IntegrationSecurityError("metadata_endpoint_rejected")


def guarded_connection(address, timeout=socket._GLOBAL_DEFAULT_TIMEOUT, source_address=None, **kwargs):
    """Resolve once, check every result, and connect to the selected numeric IP.

    Private LAN addresses and loopback remain usable for NAS-local services.
    HTTPConnection retains the configured hostname for Host and HTTPS SNI.
    """
    host, port = address
    host = validate_target_host(host)
    resolved = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    for family, kind, proto, canonname, sockaddr in resolved:
        validate_target_address(ipaddress.ip_address(sockaddr[0]))
    deadline = time.monotonic() + float(timeout) if isinstance(timeout, (int, float)) else None
    last_error = None
    for family, kind, proto, canonname, sockaddr in resolved:
        connection = None
        try:
            connection = socket.socket(family, kind, proto)
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("connection deadline exceeded")
                connection.settimeout(remaining)
            elif timeout is None:
                connection.settimeout(None)
            if source_address:
                connection.bind(source_address)
            connection.connect(sockaddr)
            return connection
        except OSError as exc:
            last_error = exc
            if connection is not None:
                connection.close()
    if last_error is not None:
        raise last_error
    raise OSError("no usable addresses")


def validate_request_url(raw: str):
    if any(ord(ch) <= 32 for ch in raw) or "\\" in raw:
        raise IntegrationSecurityError("invalid_base_url")
    try:
        parsed = urlsplit(raw)
        port = parsed.port
        hostname = parsed.hostname
    except ValueError as exc:
        raise IntegrationSecurityError("invalid_base_url") from exc
    if parsed.scheme not in {"http", "https"} or not hostname:
        raise IntegrationSecurityError("invalid_base_url")
    if parsed.username is not None or parsed.password is not None or parsed.fragment:
        raise IntegrationSecurityError("base_url_credentials_or_fragment_rejected")
    if port is not None and not 1 <= port <= 65535:
        raise IntegrationSecurityError("invalid_base_url_port")
    validate_target_host(hostname)
    return parsed


def validate_base_url(value: str, allow_empty: bool = False) -> str:
    raw = (value or "").strip()
    if not raw and allow_empty:
        return ""
    if len(raw) > 2048:
        raise IntegrationSecurityError("base_url_too_long")
    parsed = validate_request_url(raw)
    if parsed.username or parsed.password or parsed.fragment or parsed.query:
        raise IntegrationSecurityError("base_url_credentials_or_query_rejected")
    if any(ord(ch) < 32 for ch in raw):
        raise IntegrationSecurityError("invalid_base_url")
    host = validate_target_host(parsed.hostname)
    try:
        port = parsed.port
    except ValueError as exc:
        raise IntegrationSecurityError("invalid_base_url_port") from exc
    host_for_netloc = f"[{host}]" if ":" in host and not host.startswith("[") else host
    netloc = f"{host_for_netloc}:{port}" if port else host_for_netloc
    path = re.sub(r"/{2,}", "/", parsed.path or "").rstrip("/")
    return urlunsplit((parsed.scheme, netloc, path, parsed.query, ""))


def safe_path(value: str, default: str = "/") -> str:
    path = (value or default).strip()
    if not path.startswith("/") or path.startswith("//") or "\\" in path:
        raise IntegrationSecurityError("invalid_api_path")
    if any(part == ".." for part in path.split("/")):
        raise IntegrationSecurityError("path_traversal_rejected")
    if len(path) > 512 or any(ord(ch) < 32 for ch in path):
        raise IntegrationSecurityError("invalid_api_path")
    return path
