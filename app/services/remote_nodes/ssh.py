from __future__ import annotations

import base64
import errno
import hashlib
import io
import ipaddress
import posixpath
import re
import shlex
import socket
import stat
import time
import uuid

from .store import RemoteNodeError

HOST_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,253}$")
IDENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
MAX_OUTPUT = 1_000_000
MAX_FILE_READ = 2 * 1024 * 1024
MAX_FILE_UPLOAD = 20 * 1024 * 1024


def _paramiko():
    try:
        import paramiko
        return paramiko
    except Exception as exc:
        raise RemoteNodeError("ssh_dependency_missing", "Paramiko is not installed; install the T07 repair requirements", 503) from exc


def validate_host(host: str) -> str:
    value = str(host or "").strip().rstrip(".")
    if not value or len(value) > 253 or not HOST_RE.fullmatch(value) or value.startswith("-"):
        raise RemoteNodeError("invalid_ssh_host", "A valid SSH host or IP address is required", 422)
    if value.casefold() in {"localhost", "metadata", "metadata.google.internal", "instance-data"}:
        raise RemoteNodeError("ssh_host_rejected", "Loopback and metadata hostnames are not allowed", 422)
    try:
        return value.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise RemoteNodeError("invalid_ssh_host", "The SSH hostname is invalid", 422) from exc


def _validate_ip(raw: str):
    try:
        ip = ipaddress.ip_address(raw)
    except ValueError:
        return
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast:
        raise RemoteNodeError("ssh_address_rejected", "Loopback, link-local, unspecified and multicast addresses are not allowed", 422)
    if str(ip) in {"169.254.169.254", "100.100.100.200"}:
        raise RemoteNodeError("ssh_metadata_address_rejected", "Cloud metadata addresses are not allowed", 422)


def _resolved_addresses(host: str, port: int):
    host = validate_host(host)
    try:
        rows = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise RemoteNodeError("ssh_dns_failed", "The SSH host could not be resolved", 502) from exc
    if not rows:
        raise RemoteNodeError("ssh_dns_empty", "The SSH host did not resolve to an address", 502)
    result = []
    seen = set()
    for family, socktype, proto, canonname, sockaddr in rows:
        _validate_ip(sockaddr[0])
        key = (family, socktype, proto, sockaddr)
        if key not in seen:
            seen.add(key)
            result.append(key)
    return result


def fingerprint(key) -> str:
    digest = hashlib.sha256(key.asbytes()).digest()
    return "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")


def _connect_socket(host: str, port: int, timeout: float = 8.0):
    last_error = None
    for family, socktype, proto, sockaddr in _resolved_addresses(host, port):
        sock = socket.socket(family, socktype, proto)
        sock.settimeout(timeout)
        try:
            sock.connect(sockaddr)
            return sock
        except OSError as exc:
            last_error = exc
            sock.close()
    raise RemoteNodeError("ssh_connect_failed", "Could not connect to the SSH host", 502) from last_error


def diagnose_tcp(host: str, port: int) -> dict:
    """Classify why an SSH endpoint is unreachable, without authenticating."""
    try:
        addresses = _resolved_addresses(host, port)
    except RemoteNodeError as exc:
        return {"stage": "address", "code": exc.code, "reachable": False}
    last = "connection_failed"
    for family, socktype, proto, sockaddr in addresses:
        sock = socket.socket(family, socktype, proto)
        sock.settimeout(4)
        try:
            sock.connect(sockaddr)
        except ConnectionRefusedError:
            sock.close()
            last = "connection_refused"
            continue
        except (socket.timeout, TimeoutError):
            sock.close()
            last = "timed_out"
            continue
        except OSError:
            sock.close()
            last = "network_unreachable"
            continue
        try:
            banner = sock.recv(256)
        except (socket.timeout, TimeoutError, OSError):
            banner = b""
        finally:
            sock.close()
        text = banner.decode("utf-8", "replace").strip()
        code = "ssh_ok" if text.startswith("SSH-") else "not_ssh"
        return {"stage": "banner", "code": code, "reachable": True, "banner": text[:120], "address": sockaddr[0]}
    return {"stage": "tcp", "code": last, "reachable": False}


def probe_host_key(host: str, port: int) -> dict:
    paramiko = _paramiko()
    try:
        transport = paramiko.Transport(_connect_socket(host, port))
    except RemoteNodeError:
        raise
    except Exception as exc:
        raise RemoteNodeError("ssh_host_key_probe_failed", "Could not open the SSH transport", 502) from exc
    try:
        transport.start_client(timeout=8)
        key = transport.get_remote_server_key()
        return {"key_type": key.get_name(), "key_data": base64.b64encode(key.asbytes()).decode("ascii"),
                "fingerprint": fingerprint(key), "host": validate_host(host), "port": int(port)}
    except Exception as exc:
        raise RemoteNodeError("ssh_host_key_probe_failed", "Could not retrieve the SSH host key", 502) from exc
    finally:
        transport.close()


def _load_private_key(credentials: dict):
    paramiko = _paramiko()
    raw = str(credentials.get("private_key") or "")
    if not raw.strip():
        return None
    passphrase = credentials.get("passphrase") or None
    for name in ("Ed25519Key", "RSAKey", "ECDSAKey", "DSSKey"):
        key_class = getattr(paramiko, name, None)
        if key_class is None:
            continue
        try:
            return key_class.from_private_key(io.StringIO(raw), password=passphrase)
        except Exception:
            continue
    raise RemoteNodeError("ssh_private_key_invalid", "The private key could not be parsed; check its format and passphrase", 422)


class SSHConnection:
    def __init__(self, node: dict, timeout: float = 10.0):
        self.node = node
        self.timeout = max(3.0, min(float(timeout), 30.0))
        self.transport = None
        self._paramiko = _paramiko()

    def __enter__(self):
        node = self.node
        if not node.get("host_key_fingerprint") or not node.get("host_key_data"):
            raise RemoteNodeError("ssh_host_key_untrusted", "Verify and trust the SSH host fingerprint before connecting", 409)
        try:
            transport = self._paramiko.Transport(_connect_socket(node["host"], int(node["port"]), self.timeout))
        except RemoteNodeError:
            raise
        except Exception as exc:
            raise RemoteNodeError("ssh_connection_failed", "The SSH transport could not be opened", 502) from exc
        try:
            transport.banner_timeout = self.timeout
            transport.auth_timeout = self.timeout
            transport.start_client(timeout=self.timeout)
            server_key = transport.get_remote_server_key()
            if fingerprint(server_key) != node["host_key_fingerprint"]:
                raise RemoteNodeError("ssh_host_key_changed", "The SSH host key changed; connection was refused", 409)
            expected = base64.b64decode(node["host_key_data"], validate=True)
            if server_key.asbytes() != expected:
                raise RemoteNodeError("ssh_host_key_changed", "The SSH host key does not match the pinned key", 409)
            credentials = node.get("credentials", {})
            auth_method = node.get("auth_method", "key")
            key = _load_private_key(credentials) if auth_method in {"key", "key_or_password"} else None
            auth_error = None
            if key is not None:
                try:
                    transport.auth_publickey(node["username"], key)
                except Exception as exc:
                    auth_error = exc
            if not transport.is_authenticated() and auth_method in {"password", "key_or_password"} and credentials.get("password"):
                try:
                    transport.auth_password(node["username"], str(credentials["password"]))
                except Exception as exc:
                    auth_error = exc
            if not transport.is_authenticated():
                raise RemoteNodeError("ssh_auth_failed", "SSH authentication failed", 401) from auth_error
            self.transport = transport
            return self
        except RemoteNodeError:
            transport.close()
            raise
        except Exception as exc:
            transport.close()
            raise RemoteNodeError("ssh_connection_failed", "The SSH connection could not be established", 502) from exc

    def __exit__(self, exc_type, exc, tb):
        if self.transport is not None:
            self.transport.close()
            self.transport = None

    def exec_argv(self, argv: list[str], *, timeout: float | None = None, max_bytes: int = MAX_OUTPUT) -> dict:
        if not self.transport or not self.transport.is_authenticated():
            raise RemoteNodeError("ssh_not_connected", "The SSH connection is not authenticated", 503)
        if not argv or len(argv) > 80 or any(not isinstance(x, str) or "\x00" in x for x in argv):
            raise RemoteNodeError("ssh_command_invalid", "The remote operation arguments are invalid", 422)
        command = " ".join(shlex.quote(x) for x in argv)
        channel = None
        try:
            channel = self.transport.open_session(timeout=self.timeout)
            channel.settimeout(0.25)
            channel.exec_command(command)
            deadline = time.monotonic() + (self.timeout if timeout is None else max(1.0, min(float(timeout), 60.0)))
            stdout, stderr = bytearray(), bytearray()
            while True:
                while channel.recv_ready():
                    stdout.extend(channel.recv(65536))
                while channel.recv_stderr_ready():
                    stderr.extend(channel.recv_stderr(65536))
                if len(stdout) + len(stderr) > max_bytes:
                    raise RemoteNodeError("ssh_output_too_large", "The remote command output exceeded the limit", 413)
                if channel.exit_status_ready() and not channel.recv_ready() and not channel.recv_stderr_ready():
                    break
                if time.monotonic() > deadline:
                    raise RemoteNodeError("ssh_command_timeout", "The remote operation timed out", 504)
                time.sleep(0.03)
            return {"exit_code": channel.recv_exit_status(), "stdout": stdout.decode("utf-8", "replace"),
                    "stderr": stderr.decode("utf-8", "replace")}
        except RemoteNodeError:
            raise
        except Exception as exc:
            raise RemoteNodeError("ssh_command_failed", "The remote command channel failed", 502) from exc
        finally:
            if channel is not None:
                channel.close()

    def open_sftp(self):
        if not self.transport or not self.transport.is_authenticated():
            raise RemoteNodeError("ssh_not_connected", "The SSH connection is not authenticated", 503)
        try:
            return self.transport.open_sftp_client()
        except Exception as exc:
            raise RemoteNodeError("ssh_sftp_unavailable", "The remote SFTP subsystem is unavailable", 502) from exc


def safe_container_id(value: str) -> str:
    text = str(value or "")
    if not IDENT_RE.fullmatch(text):
        raise RemoteNodeError("invalid_container_identifier", "The container identifier is invalid", 422)
    return text


def safe_project_name(value: str) -> str:
    text = str(value or "")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}", text):
        raise RemoteNodeError("invalid_compose_project", "The Compose project name is invalid", 422)
    return text


def safe_remote_path(path: str, roots: list[str]) -> tuple[str, str]:
    if not isinstance(path, str) or not path.startswith("/") or "\\" in path or "\x00" in path:
        raise RemoteNodeError("invalid_remote_path", "An absolute POSIX path is required", 422)
    parts = path.split("/")
    if any(part in {".", ".."} for part in parts):
        raise RemoteNodeError("remote_path_traversal", "Path traversal is not allowed", 422)
    normalized = posixpath.normpath(path)
    allowed = []
    for root in roots:
        if not isinstance(root, str) or not root.startswith("/") or ".." in root.split("/") or "\\" in root:
            continue
        allowed.append(posixpath.normpath(root))
    matched = next((root for root in allowed if normalized == root or normalized.startswith(root.rstrip("/") + "/")), None)
    if matched is None:
        raise RemoteNodeError("remote_path_outside_roots", "The path is outside the node's approved file roots", 403)
    return normalized, matched


def _sftp_check_path(sftp, path: str, root: str, *, allow_missing_leaf: bool = False):
    try:
        root_stat = sftp.lstat(root)
    except OSError as exc:
        raise RemoteNodeError("remote_root_unavailable", "The approved remote root is unavailable", 404) from exc
    if stat.S_ISLNK(root_stat.st_mode) or not stat.S_ISDIR(root_stat.st_mode):
        raise RemoteNodeError("remote_root_unsafe", "The approved remote root must be a real directory", 403)
    relative = posixpath.relpath(path, root)
    current = root
    if relative == ".":
        return root_stat
    parts = relative.split("/")
    for index, part in enumerate(parts):
        if part in {"", ".", ".."}:
            raise RemoteNodeError("remote_path_traversal", "Path traversal is not allowed", 422)
        current = posixpath.join(current, part)
        try:
            info = sftp.lstat(current)
        except OSError:
            if allow_missing_leaf and index == len(parts) - 1:
                return None
            raise RemoteNodeError("remote_path_not_found", "The remote path was not found", 404)
        if stat.S_ISLNK(info.st_mode):
            raise RemoteNodeError("remote_symlink_rejected", "Symbolic links are not followed by the remote file browser", 403)
        if index < len(parts) - 1 and not stat.S_ISDIR(info.st_mode):
            raise RemoteNodeError("remote_path_not_directory", "A parent path component is not a directory", 422)
    return info


def sftp_list(sftp, raw_path: str, roots: list[str]) -> dict:
    path, root = safe_remote_path(raw_path, roots)
    _sftp_check_path(sftp, path, root)
    entries = []
    for item in sftp.listdir_attr(path):
        child = posixpath.join(path, item.filename)
        try:
            info = sftp.lstat(child)
        except OSError:
            continue
        kind = "symlink" if stat.S_ISLNK(info.st_mode) else "directory" if stat.S_ISDIR(info.st_mode) else "file" if stat.S_ISREG(info.st_mode) else "other"
        entries.append({"name": item.filename[:255], "path": child, "kind": kind,
                        "size": int(getattr(info, "st_size", 0)),
                        "modified_at": int(getattr(info, "st_mtime", 0)),
                        "mode": int(getattr(info, "st_mode", 0)) & 0o777})
    entries.sort(key=lambda x: (x["kind"] != "directory", x["name"].casefold()))
    return {"path": path, "root": root, "items": entries[:1000]}


def sftp_read(sftp, raw_path: str, roots: list[str]) -> dict:
    path, root = safe_remote_path(raw_path, roots)
    info = _sftp_check_path(sftp, path, root)
    if not stat.S_ISREG(info.st_mode):
        raise RemoteNodeError("remote_file_not_regular", "Only regular files can be read", 422)
    if int(info.st_size) > MAX_FILE_READ:
        raise RemoteNodeError("remote_file_too_large", "The file exceeds the 2 MiB preview limit", 413)
    with sftp.open(path, "rb") as stream:
        data = stream.read(MAX_FILE_READ + 1)
    if len(data) > MAX_FILE_READ:
        raise RemoteNodeError("remote_file_too_large", "The file exceeds the 2 MiB preview limit", 413)
    return {"path": path, "size": len(data), "content_base64": base64.b64encode(data).decode("ascii")}


def sftp_upload(sftp, raw_path: str, roots: list[str], content: bytes) -> dict:
    if len(content) > MAX_FILE_UPLOAD:
        raise RemoteNodeError("remote_upload_too_large", "The upload is limited to 20 MiB", 413)
    path, root = safe_remote_path(raw_path, roots)
    parent = posixpath.dirname(path)
    _sftp_check_path(sftp, parent, root)
    parent_info = sftp.lstat(parent)
    if not stat.S_ISDIR(parent_info.st_mode):
        raise RemoteNodeError("remote_parent_not_directory", "The upload parent must be a directory", 422)
    try:
        sftp.lstat(path)
        raise RemoteNodeError("remote_file_exists", "Uploads do not overwrite existing files", 409)
    except OSError:
        pass
    temporary = posixpath.join(parent, ".qnap-upload-" + uuid.uuid4().hex + ".tmp")
    try:
        with sftp.open(temporary, "wx") as stream:
            stream.write(content)
            stream.flush()
        sftp.rename(temporary, path)
    except Exception as exc:
        try:
            sftp.remove(temporary)
        except Exception:
            pass
        if isinstance(exc, RemoteNodeError):
            raise
        raise RemoteNodeError("remote_upload_failed", "The remote upload could not be completed", 502) from exc
    return {"path": path, "size": len(content), "created": True}
