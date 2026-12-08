"""Password-encrypted, offline native backup and transactional restore.

The application's lifespan must hold ``runtime_lock`` for the entire lifespan.
This module deliberately treats application SQLite schemas as opaque snapshots.
It never opens a Docker socket or writes an external Compose/volume path.
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import io
import json
import os
import re
import sqlite3
import stat
import tempfile
import time
import uuid
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Iterator, Sequence

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt


FORMAT = "qnap-monitoring-native"
SCHEMA_VERSION = 1
MAGIC = b"QNAPMBK\x00\x01"
DATABASES = ("app.db", "integrations.db", "security-center.db")
KEYS = ("notifications.key", "integrations.key", "navigation.key", "security-center.key")
ASSET_ROOTS = ("icons", "custom", "uploads", "navigation-icons")
EXTERNAL_KEY_ENV = "QNAP_NAVIGATION_ENCRYPTION_KEY"
MAX_ARCHIVE_BYTES = 128 * 1024 * 1024
MAX_TOTAL_BYTES = 256 * 1024 * 1024
MAX_FILE_BYTES = 128 * 1024 * 1024
MAX_ASSET_BYTES = 8 * 1024 * 1024
MAX_MANIFEST_BYTES = 1024 * 1024
MAX_FILES = 4096
MAX_JOURNAL_BYTES = 1024 * 1024
CHUNK = 1024 * 1024
MAINTENANCE_DIR = ".qnap-maintenance"
TERMINAL_STATES = {"complete", "rolled_back"}
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_UUID = re.compile(r"^[0-9a-f]{32}$")


class BackupError(RuntimeError):
    """Public error with a stable, non-sensitive code."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _fail(code: str, message: str) -> None:
    raise BackupError(code, message)


def _json_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            _fail("duplicate_json_key", "The archive contains ambiguous JSON fields.")
        result[key] = value
    return result


def _json_load(raw: bytes) -> Any:
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_no_duplicates)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise BackupError("invalid_json", "The archive metadata is not valid JSON.") from exc


def _relative(value: Any) -> str:
    if not isinstance(value, str) or not value or len(value) > 1024:
        _fail("invalid_path", "The archive contains an invalid relative path.")
    if "\\" in value or ":" in value or any(ord(c) < 32 for c in value):
        _fail("invalid_path", "The archive contains an unsafe path.")
    path = PurePosixPath(value)
    if not path.parts or path.is_absolute() or path.as_posix() != value or any(p in {".", ".."} for p in path.parts):
        _fail("invalid_path", "The archive contains an unsafe path.")
    return value


def _root(data_dir: Path, *, create: bool = False) -> Path:
    path = Path(data_dir).expanduser().absolute()
    if path.is_symlink():
        _fail("data_dir_symlink", "The data directory must be a real directory.")
    if create:
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = path.resolve(strict=True)
    if path == Path(path.anchor) or not path.is_dir():
        _fail("invalid_data_dir", "A dedicated application data directory is required.")
    return path


def _guard(root: Path, relative: str, *, allow_missing: bool = True) -> Path:
    relative = _relative(relative)
    path = root
    parts = PurePosixPath(relative).parts
    for index, part in enumerate(parts):
        path = path / part
        try:
            metadata = path.lstat()
        except FileNotFoundError:
            if allow_missing:
                continue
            raise BackupError("file_missing", "A required application file is missing.")
        if stat.S_ISLNK(metadata.st_mode):
            _fail("symlink_rejected", "Symbolic links are not included in native operations.")
        if index < len(parts) - 1 and not stat.S_ISDIR(metadata.st_mode):
            _fail("parent_not_directory", "A target parent is not a directory.")
    return path


def _open_regular(path: Path, *, limit: int = MAX_FILE_BYTES):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        meta = os.fstat(fd)
        if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1:
            _fail("special_file_rejected", "Only regular files with one link are supported.")
        if meta.st_size > limit:
            _fail("size_limit", "A file exceeds the native archive size limit.")
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def _read_regular(path: Path, *, limit: int = MAX_FILE_BYTES) -> bytes:
    with _open_regular(path, limit=limit) as source:
        data = source.read(limit + 1)
    if len(data) > limit:
        _fail("size_limit", "A file grew beyond the native archive size limit.")
    return data


def _fsync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _private_dir(root: Path, relative: str) -> Path:
    path = _guard(root, relative)
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    # All parents in this namespace are owned application maintenance directories.
    current = root
    for part in PurePosixPath(relative).parts:
        current = current / part
        os.chmod(current, 0o700, follow_symlinks=False)
    return path


def _new_file(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        _fsync_dir(path.parent)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            path.unlink()
        raise


def _atomic_file(root: Path, relative: str, data: bytes) -> None:
    target = _guard(root, relative)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    _guard(root, relative)
    if target.exists():
        with _open_regular(target):
            pass
    fd, temporary = tempfile.mkstemp(prefix=".qnap-restore-", dir=target.parent)
    temp = Path(temporary)
    try:
        with os.fdopen(fd, "wb") as output:
            os.fchmod(output.fileno(), 0o600)
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temp, target)
        _fsync_dir(target.parent)
    finally:
        with contextlib.suppress(FileNotFoundError):
            temp.unlink()


def _journal(root: Path) -> dict[str, Any] | None:
    path = _guard(root, f"{MAINTENANCE_DIR}/restore-journal.json")
    if not path.exists():
        return None
    value = _json_load(_read_regular(path, limit=MAX_JOURNAL_BYTES))
    if not isinstance(value, dict) or value.get("version") != 1 or value.get("state") not in {
        "prepared", "applying", "rollback_required", "complete", "rolled_back"
    }:
        _fail("restore_journal_invalid", "The maintenance journal requires administrator recovery.")
    if not isinstance(value.get("transaction_id"), str) or not _UUID.fullmatch(value["transaction_id"]):
        _fail("restore_journal_invalid", "The maintenance journal transaction identifier is invalid.")
    return value


def _write_journal(root: Path, value: dict[str, Any]) -> None:
    payload = _json_bytes(value)
    if len(payload) > MAX_JOURNAL_BYTES:
        _fail("journal_too_large", "The restore plan exceeds the journal limit.")
    _private_dir(root, MAINTENANCE_DIR)
    _atomic_file(root, f"{MAINTENANCE_DIR}/restore-journal.json", payload)
    _atomic_file(root, f"{MAINTENANCE_DIR}/transactions/{value['transaction_id']}/report.json", payload)


def _require_clean_journal(root: Path) -> None:
    journal = _journal(root)
    if journal and journal["state"] not in TERMINAL_STATES:
        _fail("restore_recovery_required", "An interrupted restore must be recovered before application startup.")


@contextlib.contextmanager
def _lock(data_dir: Path, operation: int, *, allow_pending: bool = False) -> Iterator[Path]:
    root = _root(data_dir, create=True)
    lock_path = _guard(root, ".qnap-maintenance.lock")
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        metadata = os.fstat(fd)
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
            _fail("invalid_lock_file", "The maintenance lock is not a regular private file.")
        os.fchmod(fd, 0o600)
        try:
            fcntl.flock(fd, operation | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise BackupError("maintenance_busy", "Stop every application process using this data directory before offline maintenance.") from exc
        if not allow_pending:
            _require_clean_journal(root)
        yield root
    finally:
        with contextlib.suppress(OSError):
            fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


@contextlib.contextmanager
def runtime_lock(data_dir: Path) -> Iterator[Path]:
    """Hold before starting any application DB, collector, worker or scheduler."""
    with _lock(data_dir, fcntl.LOCK_SH) as root:
        yield root


@contextlib.contextmanager
def maintenance_lock(data_dir: Path, *, allow_pending: bool = False) -> Iterator[Path]:
    """Exclusive nonblocking lock for offline operations."""
    with _lock(data_dir, fcntl.LOCK_EX, allow_pending=allow_pending) as root:
        yield root


def _password_bytes(password: str) -> bytes:
    if not isinstance(password, str):
        _fail("password_required", "An archive password is required.")
    value = password.encode("utf-8")
    if len(password) < 12 or len(value) > 1024:
        _fail("password_length", "Use an archive password of at least 12 characters and at most 1024 UTF-8 bytes.")
    return value


def _encrypt(plain: bytes, password: str) -> bytes:
    salt = os.urandom(16)
    nonce = os.urandom(12)
    header = MAGIC + salt + nonce
    key = Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(_password_bytes(password))
    encrypted = header + AESGCM(key).encrypt(nonce, plain, header)
    if len(encrypted) > MAX_ARCHIVE_BYTES:
        _fail("archive_size_limit", "The encrypted archive exceeds 128 MiB; reduce the selected scope.")
    return encrypted


def _decrypt(raw: bytes, password: str) -> bytes:
    offset = len(MAGIC)
    if len(raw) < offset + 16 + 12 + 16 or len(raw) > MAX_ARCHIVE_BYTES or not raw.startswith(MAGIC):
        _fail("unsupported_archive", "This is not a supported encrypted QNAP Monitoring archive.")
    salt, nonce = raw[offset:offset + 16], raw[offset + 16:offset + 28]
    header = raw[:offset + 28]
    key = Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(_password_bytes(password))
    try:
        return AESGCM(key).decrypt(nonce, raw[offset + 28:], header)
    except InvalidTag as exc:
        raise BackupError("archive_authentication_failed", "The password is incorrect or the encrypted archive was changed.") from exc


def _asset_selection(asset_roots: Sequence[str]) -> tuple[str, ...]:
    selected = tuple(sorted(set(asset_roots)))
    if any(root not in ASSET_ROOTS for root in selected):
        _fail("asset_root_not_allowed", "Select only an explicitly supported application asset directory.")
    return selected


def _walk_assets(root: Path, asset_root: str) -> list[tuple[str, Path]]:
    base = _guard(root, asset_root)
    if not base.exists():
        return []
    if not base.is_dir():
        _fail("asset_root_not_directory", "An application asset root is not a directory.")
    files: list[tuple[str, Path]] = []
    for current, directories, filenames in os.walk(base, followlinks=False):
        directories.sort()
        filenames.sort()
        for name in directories:
            path = Path(current) / name
            if path.is_symlink() or not path.is_dir():
                _fail("asset_symlink_rejected", "Application assets may not contain directory links.")
        for name in filenames:
            path = Path(current) / name
            relative = path.relative_to(root).as_posix()
            _guard(root, relative, allow_missing=False)
            with _open_regular(path, limit=MAX_ASSET_BYTES):
                pass
            files.append((relative, path))
            if len(files) > MAX_FILES:
                _fail("file_count_limit", "The asset selection exceeds the native archive file limit.")
    return files


def _sqlite_snapshot(source: Path, target: Path) -> bytes:
    with _open_regular(source):
        pass
    for suffix in ("-wal", "-shm", "-journal"):
        sidecar = Path(str(source) + suffix)
        if sidecar.exists() or sidecar.is_symlink():
            with _open_regular(sidecar):
                pass
    destination_fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    os.close(destination_fd)
    start = time.monotonic()

    def progress(status: int, remaining: int, total: int) -> None:
        if time.monotonic() - start > 30:
            _fail("database_snapshot_timeout", "The SQLite snapshot exceeded its bounded maintenance time.")

    try:
        with contextlib.closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=5)) as src:
            with contextlib.closing(sqlite3.connect(target, timeout=5)) as dst:
                src.backup(dst, pages=256, progress=progress, sleep=0.05)
                dst.execute("PRAGMA journal_mode=DELETE")
                dst.commit()
        return _read_regular(target)
    except sqlite3.Error as exc:
        raise BackupError("database_snapshot_failed", "SQLite could not produce a consistent application snapshot.") from exc


def _entry(relative: str | None, archive_path: str, kind: str, data: bytes) -> dict[str, Any]:
    return {"relative_path": relative, "archive_path": archive_path, "kind": kind,
            "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def _zip_write(archive: zipfile.ZipFile, path: str, data: bytes) -> None:
    info = zipfile.ZipInfo(path)
    info.create_system = 3
    info.external_attr = (stat.S_IFREG | 0o600) << 16
    info.compress_type = zipfile.ZIP_DEFLATED
    archive.writestr(info, data, compresslevel=6)


def _collect_archive(root: Path, password: str, *, include_metrics: bool = False,
                     asset_roots: Sequence[str] = (), compose_files: Sequence[Path] = (),
                     env_files: Sequence[Path] = (), purpose: str = "backup") -> tuple[bytes, dict[str, Any]]:
    selected_assets = _asset_selection(asset_roots)
    entries: list[dict[str, Any]] = []
    archive_paths: set[str] = set()
    total = 0
    output = io.BytesIO()
    maintenance = _private_dir(root, MAINTENANCE_DIR)
    with tempfile.TemporaryDirectory(prefix="snapshot-", dir=maintenance) as temporary:
        temporary_root = Path(temporary)
        os.chmod(temporary_root, 0o700)
        with zipfile.ZipFile(output, "w", allowZip64=False) as archive:
            def add(relative: str | None, archive_path: str, kind: str, data: bytes) -> None:
                nonlocal total
                _relative(archive_path)
                if archive_path.casefold() in archive_paths:
                    _fail("duplicate_source_path", "The selection contains paths that differ only in case.")
                archive_paths.add(archive_path.casefold())
                total += len(data)
                if len(data) > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES or len(entries) >= MAX_FILES:
                    _fail("payload_size_limit", "The selected native archive scope exceeds its bounded size or file count.")
                entries.append(_entry(relative, archive_path, kind, data))
                _zip_write(archive, archive_path, data)
                if output.tell() > MAX_ARCHIVE_BYTES - 65536:
                    _fail("archive_size_limit", "The archive exceeds its encrypted size limit.")

            for name in (*DATABASES, *(('metrics.db',) if include_metrics else ())):
                path = _guard(root, name)
                if path.exists():
                    add(name, "payload/" + name, "database", _sqlite_snapshot(path, temporary_root / name))
            for name in KEYS:
                path = _guard(root, name)
                if path.exists():
                    key = _read_regular(path, limit=64 * 1024)
                    if not key:
                        _fail("empty_key_file", "A credential key file is empty.")
                    add(name, "payload/" + name, "key", key)
            for asset_root in selected_assets:
                for relative, path in _walk_assets(root, asset_root):
                    add(relative, "payload/" + relative, "asset", _read_regular(path, limit=MAX_ASSET_BYTES))
            for kind, files in (("compose", compose_files), ("env", env_files)):
                if len(files) > 100:
                    _fail("external_file_limit", "At most 100 files per external configuration scope are supported.")
                for index, original in enumerate(files, start=1):
                    source = Path(original).expanduser().absolute()
                    if source.is_symlink():
                        _fail("external_symlink_rejected", "External configuration files must be regular files.")
                    if kind == "compose" and source.suffix.lower() not in {".yaml", ".yml"}:
                        _fail("compose_extension", "Compose configuration selection requires .yaml or .yml files.")
                    if kind == "env" and not (source.name == ".env" or source.name.startswith(".env.") or source.suffix == ".env"):
                        _fail("env_extension", "Environment selection requires an explicitly named .env file.")
                    suffix = ".yaml" if kind == "compose" else ".env"
                    archive_path = f"exports/{kind}/{index:04d}{suffix}"
                    add(None, archive_path, kind, _read_regular(source, limit=8 * 1024 * 1024))
                    entries[-1]["original_name"] = source.name
            names = {entry["relative_path"] for entry in entries}
            for database, key in (("integrations.db", "integrations.key"), ("security-center.db", "security-center.key")):
                if database in names and key not in names:
                    _fail("credential_key_missing", "A selected database is missing its companion credential key.")
            manifest = {
                "format": FORMAT, "schema_version": SCHEMA_VERSION, "purpose": purpose,
                "archive_id": uuid.uuid4().hex, "created_at": int(time.time()), "module": "T07.2",
                "asset_roots": list(selected_assets), "entries": entries,
                "external_key_dependencies": [EXTERNAL_KEY_ENV] if os.environ.get(EXTERNAL_KEY_ENV) else [],
                "database_scope": "opaque-sqlite-snapshots", "restore_mode": "offline-overlay",
            }
            metadata = _json_bytes(manifest)
            if len(metadata) > MAX_MANIFEST_BYTES:
                _fail("manifest_size_limit", "The native manifest exceeds its limit.")
            _zip_write(archive, "manifest.json", metadata)
    return _encrypt(output.getvalue(), password), manifest


def _validate_payload_path(entry: dict[str, Any], asset_roots: Sequence[str]) -> None:
    kind = entry.get("kind")
    if not isinstance(kind, str):
        _fail("entry_kind_invalid", "The native manifest contains an invalid file type.")
    archive_path = _relative(entry.get("archive_path"))
    relative = entry.get("relative_path")
    if kind == "database":
        valid = isinstance(relative, str) and relative in {*DATABASES, "metrics.db"}
    elif kind == "key":
        valid = isinstance(relative, str) and relative in KEYS
    elif kind == "asset":
        relative = _relative(relative)
        valid = PurePosixPath(relative).parts[0] in asset_roots and len(PurePosixPath(relative).parts) >= 2
    elif kind in {"compose", "env"}:
        suffix = "yaml" if kind == "compose" else "env"
        valid = relative is None and bool(re.fullmatch(rf"exports/{kind}/[0-9]{{4}}\.{suffix}", archive_path))
    else:
        valid = False
    if not valid or (kind in {"database", "key", "asset"} and archive_path != "payload/" + str(relative)):
        _fail("payload_not_allowed", "The archive contains a file outside the supported native scope.")
    if type(entry.get("size")) is not int or not 0 <= entry["size"] <= MAX_FILE_BYTES:
        _fail("entry_size_invalid", "The native manifest contains an invalid file size.")
    if kind == "asset" and entry["size"] > MAX_ASSET_BYTES:
        _fail("asset_size_limit", "An asset exceeds the supported size.")
    if not isinstance(entry.get("sha256"), str) or not _HEX64.fullmatch(entry["sha256"]):
        _fail("digest_invalid", "The native manifest contains an invalid digest.")


@contextlib.contextmanager
def _open_archive(path: Path, password: str) -> Iterator[tuple[zipfile.ZipFile, dict[str, Any], str]]:
    raw = _read_regular(Path(path), limit=MAX_ARCHIVE_BYTES)
    digest = hashlib.sha256(raw).hexdigest()
    plain = _decrypt(raw, password)
    del raw
    try:
        with zipfile.ZipFile(io.BytesIO(plain), "r") as archive:
            members = archive.infolist()
            if not members or len(members) > MAX_FILES + 1:
                _fail("file_count_limit", "The archive contains too many files.")
            names: set[str] = set()
            total = 0
            for member in members:
                path_name = _relative(member.filename)
                if path_name.casefold() in names:
                    _fail("duplicate_archive_path", "The archive contains duplicate or ambiguous paths.")
                names.add(path_name.casefold())
                kind = stat.S_IFMT(member.external_attr >> 16)
                if member.is_dir() or kind not in {0, stat.S_IFREG} or member.flag_bits & 1:
                    _fail("archive_type_rejected", "The archive contains a special, linked or nested-encrypted entry.")
                if member.compress_type not in {zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED}:
                    _fail("compression_not_supported", "The archive uses an unsupported compression method.")
                if member.file_size > MAX_FILE_BYTES:
                    _fail("entry_size_limit", "The archive contains an oversized entry.")
                total += member.file_size
                if total > MAX_TOTAL_BYTES + MAX_MANIFEST_BYTES:
                    _fail("payload_size_limit", "The expanded archive exceeds its size limit.")
            try:
                manifest_info = archive.getinfo("manifest.json")
            except KeyError as exc:
                raise BackupError("manifest_missing", "The native archive manifest is missing.") from exc
            if manifest_info.file_size > MAX_MANIFEST_BYTES:
                _fail("manifest_size_limit", "The archive manifest is oversized.")
            manifest = _json_load(archive.read(manifest_info))
            if not isinstance(manifest, dict) or manifest.get("format") != FORMAT or type(manifest.get("schema_version")) is not int or manifest["schema_version"] != SCHEMA_VERSION:
                _fail("unsupported_schema", "The native backup schema version is unsupported.")
            if manifest.get("purpose") not in {"backup", "pre-restore", "import_before_change"}:
                _fail("archive_purpose_invalid", "The native archive purpose is unsupported.")
            if not isinstance(manifest.get("archive_id"), str) or not _UUID.fullmatch(manifest["archive_id"]):
                _fail("archive_id_invalid", "The native archive identifier is invalid.")
            if type(manifest.get("created_at")) is not int or not 0 <= manifest["created_at"] <= 2**63 - 1:
                _fail("archive_time_invalid", "The native archive creation time is invalid.")
            assets = manifest.get("asset_roots")
            entries = manifest.get("entries")
            dependencies = manifest.get("external_key_dependencies", [])
            if not isinstance(assets, list) or len(assets) > len(ASSET_ROOTS) or not all(isinstance(x, str) for x in assets):
                _fail("asset_roots_invalid", "The archive asset roots are invalid.")
            _asset_selection(assets)
            if not isinstance(entries, list) or len(entries) > MAX_FILES or not all(isinstance(x, dict) for x in entries):
                _fail("entries_invalid", "The native manifest file list is invalid.")
            if not isinstance(dependencies, list) or len(dependencies) > 1 or any(x != EXTERNAL_KEY_ENV for x in dependencies):
                _fail("key_dependency_invalid", "The native archive has an unsupported external key dependency.")
            expected = {"manifest.json"}
            relative_names: set[str] = set()
            for entry in entries:
                _validate_payload_path(entry, assets)
                member_name = entry["archive_path"]
                if member_name in expected:
                    _fail("duplicate_manifest_path", "The native manifest repeats a file.")
                expected.add(member_name)
                if entry["relative_path"] is not None:
                    relative_names.add(entry["relative_path"])
                try:
                    member = archive.getinfo(member_name)
                except KeyError as exc:
                    raise BackupError("payload_missing", "A native archive payload is missing.") from exc
                if member.file_size != entry["size"]:
                    _fail("entry_size_mismatch", "A native archive file size differs from its manifest.")
                measured = 0
                hasher = hashlib.sha256()
                with archive.open(member, "r") as stream:
                    if entry["kind"] == "database":
                        header = stream.read(16)
                        if header != b"SQLite format 3\x00":
                            _fail("sqlite_header_invalid", "A native database payload does not have a SQLite header.")
                        hasher.update(header)
                        measured += len(header)
                    while block := stream.read(CHUNK):
                        measured += len(block)
                        if measured > entry["size"]:
                            _fail("entry_size_mismatch", "An expanded file exceeds its declared size.")
                        hasher.update(block)
                if measured != entry["size"] or hasher.hexdigest() != entry["sha256"]:
                    _fail("payload_digest_mismatch", "A native archive file differs from its manifest.")
            if expected != {member.filename for member in members}:
                _fail("unlisted_payload", "The archive contains files absent from its manifest.")
            for database, key in (("integrations.db", "integrations.key"), ("security-center.db", "security-center.key")):
                if database in relative_names and key not in relative_names:
                    _fail("credential_key_missing", "A native database is missing its companion credential key.")
            yield archive, manifest, digest
    except (zipfile.BadZipFile, zipfile.LargeZipFile, RuntimeError, NotImplementedError) as exc:
        if isinstance(exc, BackupError):
            raise
        raise BackupError("invalid_native_zip", "The authenticated payload is not a supported native archive.") from exc


def _summary(manifest: dict[str, Any], digest: str) -> dict[str, Any]:
    entries = manifest["entries"]
    return {
        "format": FORMAT, "schema_version": SCHEMA_VERSION, "archive_id": manifest.get("archive_id"),
        "created_at": manifest.get("created_at"), "purpose": manifest["purpose"], "sha256": digest,
        "file_count": len(entries), "expanded_bytes": sum(entry["size"] for entry in entries),
        "files": [{key: entry[key] for key in ("relative_path", "archive_path", "kind", "size", "sha256")} for entry in entries],
        "asset_roots": manifest["asset_roots"],
        "external_key_dependencies": manifest.get("external_key_dependencies", []),
        "restore_mode": "offline-overlay", "external_configuration_restore": "private-export-only",
        "notice": "Accounts, sessions and queued jobs are restored with their databases; schedulers may resume queued jobs after startup.",
    }


def inventory_native(data_dir: Path) -> dict[str, Any]:
    """Read metadata only; callers may expose this to administrators while online."""
    root = _root(data_dir)
    files = []
    for name in (*DATABASES, *KEYS, "metrics.db"):
        path = _guard(root, name)
        exists = path.exists()
        size = 0
        if exists:
            with _open_regular(path, limit=2**63 - 1) as stream:
                size = os.fstat(stream.fileno()).st_size
        files.append({"path": name, "present": exists, "size": size,
                      "default_scope": name != "metrics.db"})
    journal = _journal(root)
    return {"format": FORMAT, "schema_version": SCHEMA_VERSION, "files": files,
            "asset_roots_opt_in": list(ASSET_ROOTS), "icons_in_app_db": True,
            "encrypted_archives_required": True, "offline_required": True,
            "external_key_dependencies": [EXTERNAL_KEY_ENV] if os.environ.get(EXTERNAL_KEY_ENV) else [],
            "restore_journal": ({"transaction_id": journal["transaction_id"], "state": journal["state"],
                                 "local_key_required": bool(journal.get("local_key_required", False))} if journal else None),
            "limits": {"archive_bytes": MAX_ARCHIVE_BYTES, "expanded_bytes": MAX_TOTAL_BYTES, "files": MAX_FILES}}


def backup_native(data_dir: Path, password: str, output: Path, *, include_metrics: bool = False,
                  asset_roots: Sequence[str] = (), compose_files: Sequence[Path] = (),
                  env_files: Sequence[Path] = ()) -> dict[str, Any]:
    _password_bytes(password)
    output = Path(output).expanduser().absolute()
    if not output.parent.is_dir() or output.exists() or output.is_symlink():
        _fail("output_unavailable", "Choose a new archive filename in an existing directory.")
    with maintenance_lock(data_dir) as root:
        encrypted, manifest = _collect_archive(root, password, include_metrics=include_metrics,
                                               asset_roots=asset_roots, compose_files=compose_files, env_files=env_files)
        if not any(entry["relative_path"] == "app.db" for entry in manifest["entries"]):
            _fail("no_application_database", "The primary application database app.db is required for a native backup.")
        _new_file(output, encrypted)
        result = _summary(manifest, hashlib.sha256(encrypted).hexdigest())
        result.update({"output": str(output), "encrypted_bytes": len(encrypted), "status": "created"})
        return result


def backup_online(data_dir: Path, password: str, *, include_metrics: bool = False) -> tuple[bytes, dict[str, Any]]:
    """Create an encrypted archive while the application keeps running.

    Each SQLite file is copied with SQLite's online backup API, so every
    database is internally consistent; they are captured one after another.
    The archive has the same format as an offline backup. Restoring stays an
    offline operation because it replaces the database files.
    """
    _password_bytes(password)
    root = _root(data_dir)
    _require_clean_journal(root)
    encrypted, manifest = _collect_archive(root, password, include_metrics=include_metrics)
    if not any(entry["relative_path"] == "app.db" for entry in manifest["entries"]):
        _fail("no_application_database", "The primary application database app.db is required for a native backup.")
    summary = _summary(manifest, hashlib.sha256(encrypted).hexdigest())
    summary.update({"encrypted_bytes": len(encrypted), "status": "created", "created_online": True})
    return encrypted, summary


def inspect_native(archive: Path, password: str) -> dict[str, Any]:
    with _open_archive(Path(archive), password) as (_, manifest, digest):
        return _summary(manifest, digest)


def _local_archive_password(root: Path) -> str:
    key_path = _guard(root, "security-center.key", allow_missing=False)
    try:
        value = _read_regular(key_path, limit=1024).decode("ascii").strip()
    except UnicodeDecodeError as exc:
        raise BackupError("local_archive_key_invalid", "The existing security center key is not a supported local archive key.") from exc
    _password_bytes(value)
    return value


def create_app_snapshot(data_dir: Path, app_db: Path) -> dict[str, Any]:
    """Create a recoverable pre-change snapshot while the caller holds BEGIN IMMEDIATE.

    The caller must hold its app.db writer transaction until both snapshot creation
    and its own mutation finish. This function reads from a separate SQLite
    connection and intentionally does not acquire the global maintenance lock.
    It snapshots one database only, not a live cross-database backup.
    """
    root = _root(data_dir)
    expected = _guard(root, "app.db", allow_missing=False)
    supplied = Path(app_db).absolute()
    if supplied.is_symlink() or supplied.resolve(strict=True) != expected:
        _fail("prechange_database_mismatch", "Pre-change snapshots are restricted to the application's primary app.db.")
    password = _local_archive_password(root)
    archive_id = uuid.uuid4().hex
    directory = _private_dir(root, f"{MAINTENANCE_DIR}/prechange")
    entries: list[dict[str, Any]] = []
    output = io.BytesIO()
    with tempfile.TemporaryDirectory(prefix="prechange-", dir=directory) as temporary:
        temporary_root = Path(temporary)
        os.chmod(temporary_root, 0o700)
        with zipfile.ZipFile(output, "w", allowZip64=False) as archive:
            db_data = _sqlite_snapshot(expected, temporary_root / "app.db")
            entries.append(_entry("app.db", "payload/app.db", "database", db_data))
            _zip_write(archive, "payload/app.db", db_data)
            del db_data
            for key_name in ("notifications.key", "navigation.key"):
                key_path = _guard(root, key_name)
                if key_path.exists():
                    key = _read_regular(key_path, limit=64 * 1024)
                    if not key:
                        _fail("empty_key_file", "A credential key file is empty.")
                    entries.append(_entry(key_name, "payload/" + key_name, "key", key))
                    _zip_write(archive, "payload/" + key_name, key)
            manifest = {
                "format": FORMAT, "schema_version": SCHEMA_VERSION, "purpose": "import_before_change",
                "archive_id": archive_id, "created_at": int(time.time()), "module": "T07.2",
                "asset_roots": [], "entries": entries,
                "external_key_dependencies": [EXTERNAL_KEY_ENV] if os.environ.get(EXTERNAL_KEY_ENV) else [],
                "database_scope": "single-app-db-writer-transaction", "restore_mode": "offline-overlay",
                "local_password_source": "security-center.key",
            }
            _zip_write(archive, "manifest.json", _json_bytes(manifest))
    encrypted = _encrypt(output.getvalue(), password)
    destination = directory / f"{archive_id}.qnb"
    _new_file(destination, encrypted)
    return {"backup_id": archive_id, "sha256": hashlib.sha256(encrypted).hexdigest(), "size_bytes": len(encrypted)}


def restore_prechange(data_dir: Path, backup_id: str, confirm_sha256: str,
                      *, confirm_offline: bool = False) -> dict[str, Any]:
    """Restore a local import snapshot using its existing local encryption key."""
    if not isinstance(backup_id, str) or not _UUID.fullmatch(backup_id):
        _fail("prechange_id_invalid", "Use the exact local pre-change backup identifier.")
    root = _root(data_dir)
    archive = _guard(root, f"{MAINTENANCE_DIR}/prechange/{backup_id}.qnb", allow_missing=False)
    password = _local_archive_password(root)
    return restore_native(root, archive, password, confirm_sha256, confirm_restore=confirm_offline,
                          expected_prechange_id=backup_id)


def _remove_sidecars(root: Path, relative: str) -> None:
    if relative not in {*DATABASES, "metrics.db"}:
        return
    for suffix in ("-wal", "-shm", "-journal"):
        path = _guard(root, relative + suffix)
        if path.exists():
            with _open_regular(path):
                pass
            path.unlink()
    _fsync_dir(root)


def _restore_entry(root: Path, archive: zipfile.ZipFile, entry: dict[str, Any]) -> None:
    relative = entry["relative_path"]
    if relative is None:
        return
    _remove_sidecars(root, relative)
    _atomic_file(root, relative, archive.read(entry["archive_path"]))


def _journal_paths(journal: dict[str, Any]) -> tuple[list[str], set[str]]:
    targets, old = journal.get("targets"), journal.get("old_present")
    if not isinstance(targets, list) or len(targets) > MAX_FILES or not isinstance(old, list):
        _fail("restore_journal_invalid", "The maintenance journal target list is invalid.")
    for relative in [*targets, *old]:
        relative = _relative(relative)
        if relative not in {*DATABASES, *KEYS, "metrics.db"} and not (
            PurePosixPath(relative).parts[0] in ASSET_ROOTS and len(PurePosixPath(relative).parts) > 1
        ):
            _fail("restore_journal_invalid", "The maintenance journal contains an unsupported target.")
    if len(set(targets)) != len(targets) or not set(old).issubset(set(targets)):
        _fail("restore_journal_invalid", "The maintenance journal targets are inconsistent.")
    return targets, set(old)


def _rollback(root: Path, journal: dict[str, Any], password: str) -> None:
    targets, old_present = _journal_paths(journal)
    transaction_id = journal["transaction_id"]
    before = _guard(root, f"{MAINTENANCE_DIR}/transactions/{transaction_id}/before.qmb", allow_missing=False)
    with _open_archive(before, password) as (archive, manifest, digest):
        if digest != journal.get("before_sha256") or manifest.get("purpose") != "pre-restore":
            _fail("rollback_archive_mismatch", "The pre-restore snapshot differs from the maintenance journal.")
        by_relative = {entry["relative_path"]: entry for entry in manifest["entries"] if entry["relative_path"] is not None}
        if not old_present.issubset(by_relative):
            _fail("rollback_payload_missing", "The pre-restore snapshot lacks a required before-image.")
        for relative in reversed(targets):
            if relative in old_present:
                _restore_entry(root, archive, by_relative[relative])
            else:
                _remove_sidecars(root, relative)
                path = _guard(root, relative)
                if path.exists():
                    with _open_regular(path):
                        pass
                    path.unlink()
                    _fsync_dir(path.parent)
    journal["state"] = "rolled_back"
    journal["finished_at"] = int(time.time())
    _write_journal(root, journal)


def restore_native(data_dir: Path, archive: Path, password: str, confirm_sha256: str,
                   *, confirm_restore: bool = False, expected_prechange_id: str | None = None) -> dict[str, Any]:
    if not confirm_restore or not isinstance(confirm_sha256, str) or not _HEX64.fullmatch(confirm_sha256):
        _fail("restore_confirmation_required", "Confirm offline replacement and the exact archive SHA256 before restoring.")
    with maintenance_lock(data_dir) as root:
        with _open_archive(Path(archive), password) as (source, manifest, digest):
            if digest != confirm_sha256:
                _fail("restore_archive_changed", "The archive differs from the confirmed SHA256.")
            if manifest["purpose"] not in {"backup", "import_before_change"}:
                _fail("use_recovery_command", "A pre-restore archive is reserved for journal recovery.")
            if expected_prechange_id is not None and (manifest["purpose"] != "import_before_change" or manifest["archive_id"] != expected_prechange_id):
                _fail("prechange_archive_mismatch", "The local archive differs from the selected import snapshot.")
            for dependency in manifest.get("external_key_dependencies", []):
                if not os.environ.get(dependency):
                    _fail("external_key_required", "Re-provide the archive's external navigation encryption key environment setting before restoring.")
            entries = [entry for entry in manifest["entries"] if entry["relative_path"] is not None]
            if not any(entry["relative_path"] == "app.db" for entry in entries):
                _fail("no_application_database", "A native restore requires the primary application database app.db.")
            targets = [entry["relative_path"] for entry in entries]
            old_present = []
            for relative in targets:
                target = _guard(root, relative)
                if target.exists():
                    with _open_regular(target):
                        pass
                    old_present.append(relative)
            transaction_id = uuid.uuid4().hex
            tx = _private_dir(root, f"{MAINTENANCE_DIR}/transactions/{transaction_id}")
            encrypted_before, _ = _collect_archive(root, password,
                include_metrics="metrics.db" in targets, asset_roots=manifest["asset_roots"], purpose="pre-restore")
            _new_file(tx / "before.qmb", encrypted_before)
            journal = {"version": 1, "transaction_id": transaction_id, "state": "prepared",
                       "archive_sha256": digest, "before_sha256": hashlib.sha256(encrypted_before).hexdigest(),
                       "started_at": int(time.time()), "actor_uid": os.getuid(), "targets": targets,
                       "old_present": old_present, "export_directory": f"{MAINTENANCE_DIR}/exports/{transaction_id}",
                       "local_key_required": manifest["purpose"] == "import_before_change"}
            _write_journal(root, journal)
            try:
                journal["state"] = "applying"
                _write_journal(root, journal)
                for entry in entries:
                    _restore_entry(root, source, entry)
                exports = [entry for entry in manifest["entries"] if entry["relative_path"] is None]
                if exports:
                    _private_dir(root, journal["export_directory"])
                    for entry in exports:
                        # These files are placed only under the private recovery directory.
                        suffix = entry["archive_path"].removeprefix("exports/")
                        relative = journal["export_directory"] + "/" + suffix
                        _atomic_file(root, relative, source.read(entry["archive_path"]))
                journal["state"] = "complete"
                journal["finished_at"] = int(time.time())
                journal["external_export_count"] = len(exports)
                _write_journal(root, journal)
            except BaseException as exc:
                journal["state"] = "rollback_required"
                journal["failure_code"] = exc.code if isinstance(exc, BackupError) else type(exc).__name__
                with contextlib.suppress(Exception):
                    _write_journal(root, journal)
                try:
                    _rollback(root, journal, password)
                except BaseException as recovery_exc:
                    raise BackupError("restore_recovery_required", "Restore stopped before completion; keep the app stopped and run the recover command with this archive password.") from recovery_exc
                raise BackupError("restore_rolled_back", "Restore failed and the previous application files were restored; the encrypted pre-restore snapshot was retained.") from exc
            result = _summary(manifest, digest)
            result.update({"status": "restored", "transaction_id": transaction_id,
                "pre_restore_archive": str(tx / "before.qmb"),
                "external_export_directory": str(root / journal["export_directory"]) if journal["external_export_count"] else None,
                "journal": str(root / MAINTENANCE_DIR / "restore-journal.json"),
                "retained_unlisted_files": True})
            return result


def recover_native(data_dir: Path, password: str, confirm_transaction: str) -> dict[str, Any]:
    """Rollback an interrupted restore; never applies a new incoming archive."""
    with maintenance_lock(data_dir, allow_pending=True) as root:
        journal = _journal(root)
        if not journal or journal["state"] in TERMINAL_STATES:
            _fail("no_pending_restore", "There is no interrupted restore to recover.")
        if journal["transaction_id"] != confirm_transaction:
            _fail("recovery_confirmation_required", "Confirm the exact pending restore transaction identifier.")
        _rollback(root, journal, password)
        return {"status": "rolled_back", "transaction_id": confirm_transaction,
                "journal": str(root / MAINTENANCE_DIR / "restore-journal.json"),
                "pre_restore_archive_retained": True}


def recover_local(data_dir: Path, confirm_transaction: str) -> dict[str, Any]:
    """Recovery counterpart of restore-prechange; the local key is never printed."""
    root = _root(data_dir)
    return recover_native(root, _local_archive_password(root), confirm_transaction)
