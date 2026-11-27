from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import stat
import tempfile
import unicodedata
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from cryptography.fernet import Fernet, InvalidToken


class SecurityError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code, self.message, self.status_code = code, message, status_code


def json_bytes(value) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(value) -> str:
    return hashlib.sha256(value if isinstance(value, bytes) else json_bytes(value)).hexdigest()


def normalized_name(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).split()).casefold()


def normalized_url(value: str | None) -> str | None:
    if value in (None, ""):
        return None
    if not isinstance(value, str) or len(value) > 2048 or any(ord(c) <= 32 or ord(c) == 127 for c in value):
        raise SecurityError("invalid_url", "A navigation URL must be bounded HTTP(S) text", 422)
    try:
        p = urlsplit(value)
        port = p.port
        if p.scheme.lower() not in {"http", "https"} or not p.hostname or p.username is not None or p.password is not None:
            raise ValueError()
        host = p.hostname.encode("idna").decode("ascii").lower().rstrip(".")
        if not host or "\\" in value or "%" in host:
            raise ValueError()
        pairs = parse_qsl(p.query, keep_blank_values=True, max_num_fields=100)
        pairs += parse_qsl(p.fragment.rsplit("?", 1)[-1], keep_blank_values=True, max_num_fields=100)
        for key, _ in pairs:
            k = key.casefold().replace("-", "_")
            if any(x in k for x in ("password", "passwd", "secret", "token", "api_key", "apikey", "authorization", "signature")) or k in {"sid", "auth", "key"}:
                raise SecurityError("secret_in_url", "Move URL credentials to the integration credential configuration before importing", 422)
        authority = "[" + host + "]" if ":" in host else host
        if port is not None and port != (443 if p.scheme.lower() == "https" else 80):
            authority += ":" + str(port)
        path = re.sub(r"%[0-9a-fA-F]{2}", lambda m: m.group(0).upper(), p.path or "/")
        return urlunsplit((p.scheme.lower(), authority, path, p.query, p.fragment))
    except (ValueError, UnicodeError) as exc:
        raise SecurityError("invalid_url", "A navigation URL must have a valid host and port and contain no embedded credentials", 422) from exc


def private_directory(root: Path, name: str) -> Path:
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    current = root
    for part in Path(name).parts:
        if part in {".", "..", ""} or Path(part).is_absolute():
            raise SecurityError("unsafe_path", "A private storage path is invalid", 500)
        current = current / part
        try:
            current.mkdir(mode=0o700)
        except FileExistsError:
            pass
        info = current.lstat()
        if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):
            raise SecurityError("unsafe_path", "Private storage must use real directories", 500)
        os.chmod(current, 0o700)
    return current


def require_regular(path: Path) -> None:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode) or info.st_nlink != 1:
        raise SecurityError("unsafe_file", "Private storage must use a regular file with a single link", 500)


def atomic_private_write(path: Path, content: bytes) -> None:
    if path.exists() or path.is_symlink():
        require_regular(path)
    fd, name = tempfile.mkstemp(prefix=".qnap-write-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        parent_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(parent_fd)
        finally:
            os.close(parent_fd)
    finally:
        if os.path.exists(name):
            os.unlink(name)


class Vault:
    def __init__(self, data_dir: Path):
        root = Path(data_dir).resolve()
        root.mkdir(parents=True, exist_ok=True)
        self.path = root / "security-center.key"
        if not self.path.exists() and not self.path.is_symlink():
            existing_db = root / "security-center.db"
            if existing_db.exists() and existing_db.stat().st_size:
                raise SecurityError("security_key_missing", "Restore the existing security-center.key before opening its database", 503)
            fd, tmp = tempfile.mkstemp(prefix=".security-key-", dir=root)
            try:
                with os.fdopen(fd, "wb") as stream:
                    os.fchmod(stream.fileno(), 0o600)
                    stream.write(Fernet.generate_key())
                    stream.flush()
                    os.fsync(stream.fileno())
                try:
                    os.link(tmp, self.path)
                except FileExistsError:
                    pass
            finally:
                os.unlink(tmp)
        require_regular(self.path)
        os.chmod(self.path, 0o600)
        try:
            key = self.path.read_bytes()
            self.fernet = Fernet(key)
            self.audit_key = hashlib.sha256(b"qnap-audit-v1:" + base64.urlsafe_b64decode(key)).digest()
        except (ValueError, TypeError) as exc:
            raise SecurityError("security_key_invalid", "Restore the matching security-center.key; existing encrypted state was preserved", 503) from exc

    def seal(self, value) -> str:
        raw = json_bytes(value)
        if len(raw) > 48 * 1024 * 1024:
            raise SecurityError("state_too_large", "The staged import exceeds its storage limit", 413)
        return self.fernet.encrypt(raw).decode("ascii")

    def open(self, value: str):
        try:
            return json.loads(self.fernet.decrypt(value.encode("ascii")))
        except (InvalidToken, ValueError, TypeError, UnicodeError) as exc:
            raise SecurityError("encrypted_state_unavailable", "The stored state needs its original security-center.key", 503) from exc
