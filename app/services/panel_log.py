"""The panel's run log: what the panel did and what went wrong, kept across restarts.

Python log records from the panel (not the per-request access log) are kept in
memory for the log page and appended to ``<data>/logs/panel.log`` as JSON lines.
The file rotates at 1 MB and keeps three old files, so it never grows without
bound. Messages are redacted for common secret patterns before they are stored.
"""
from __future__ import annotations

import collections
import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Iterable

MAX_MEMORY = 3000
MAX_FILE_BYTES = 1024 * 1024
KEEP_FILES = 3
MAX_MESSAGE = 2000
LEVELS = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40, "CRITICAL": 50}
SOURCES = (
    ("docker", ("qnap.docker", "app.services.docker")),
    ("compose", ("qnap.compose", "app.services.compose")),
    ("automation", ("app.services.automation",)),
    ("notification", ("qnap.notification", "app.services.notification")),
    ("security", ("qnap.security", "app.services.security_center")),
    ("integration", ("qnap.integration", "app.services.integration")),
    ("nodes", ("qnap.nodes", "app.services.remote_nodes", "asyncssh")),
    ("web", ("uvicorn",)),
)
_SECRET = re.compile(r"(?i)((?:password|passwd|token|secret|api[_-]?key|authorization)\s*[=:]\s*)([^\s,;&\"']+)")
_URL_CREDENTIALS = re.compile(r"(://[^/\s:@]+:)[^@/\s]+@")

LOG = logging.getLogger("qnap.panel")


def _source(name: str) -> str:
    for key, prefixes in SOURCES:
        if any(name == prefix or name.startswith(prefix + ".") or name.startswith(prefix) for prefix in prefixes):
            return key
    return "system"


def redact(text: str) -> str:
    text = _SECRET.sub(lambda match: match.group(1) + "***", text)
    return _URL_CREDENTIALS.sub(r"\1***@", text)


class PanelLog(logging.Handler):
    def __init__(self, folder: Path | None):
        super().__init__(level=logging.INFO)
        self.folder = Path(folder) if folder else None
        self.records: collections.deque[dict[str, Any]] = collections.deque(maxlen=MAX_MEMORY)
        self._io = threading.Lock()
        self._next_id = 1
        if self.folder is not None:
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                os.chmod(self.folder, 0o700)
                self._load()
            except OSError:
                self.folder = None

    @property
    def path(self) -> Path | None:
        return self.folder / "panel.log" if self.folder else None

    def _files(self) -> list[Path]:
        if self.path is None:
            return []
        return [path for path in [self.path.with_name(f"panel.log.{index}") for index in range(KEEP_FILES, 0, -1)] + [self.path] if path.exists()]

    def _load(self) -> None:
        for path in self._files():
            try:
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for line in lines[-MAX_MEMORY:]:
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                if isinstance(item, dict) and isinstance(item.get("message"), str):
                    item["id"] = self._next_id
                    self._next_id += 1
                    self.records.append(item)

    def _rotate(self) -> None:
        path = self.path
        if path is None or not path.exists() or path.stat().st_size < MAX_FILE_BYTES:
            return
        for index in range(KEEP_FILES, 0, -1):
            older = path.with_name(f"panel.log.{index}")
            newer = path.with_name(f"panel.log.{index - 1}") if index > 1 else path
            if newer.exists():
                os.replace(newer, older)

    def emit(self, record: logging.LogRecord) -> None:
        if record.name.startswith("uvicorn.access"):
            return
        try:
            message = record.getMessage()
            if record.exc_info and record.exc_info[1] is not None:
                message = f"{message}: {type(record.exc_info[1]).__name__}: {record.exc_info[1]}"
            item = {
                "time": round(record.created, 3),
                "level": record.levelname if record.levelname in LEVELS else "INFO",
                "source": _source(record.name),
                "logger": record.name[:80],
                "message": redact(message)[:MAX_MESSAGE],
            }
        except Exception:
            return
        with self._io:
            item["id"] = self._next_id
            self._next_id += 1
            self.records.append(item)
            if self.path is None:
                return
            try:
                self._rotate()
                fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
                with os.fdopen(fd, "a", encoding="utf-8") as stream:
                    stream.write(json.dumps({key: value for key, value in item.items() if key != "id"}, ensure_ascii=False) + "\n")
            except OSError:
                pass

    def query(self, *, level: str = "", source: str = "", text: str = "", since_id: int = 0, limit: int = 500) -> list[dict[str, Any]]:
        minimum = LEVELS.get(level.upper(), 0) if level else 0
        needle = text.strip().casefold()
        with self._io:
            items: Iterable[dict[str, Any]] = list(self.records)
        result = [
            item for item in items
            if item["id"] > since_id
            and LEVELS.get(item["level"], 20) >= minimum
            and (not source or item["source"] == source)
            and (not needle or needle in item["message"].casefold() or needle in item.get("logger", "").casefold())
        ]
        return result[-max(1, min(limit, MAX_MEMORY)):]

    def export_text(self) -> str:
        with self._io:
            items = list(self.records)
        return "".join(
            f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(item['time']))} {item['level']:<8} [{item['source']}] {item['message']}\n"
            for item in items
        )

    def clear(self) -> None:
        with self._io:
            self.records.clear()
            for path in self._files():
                try:
                    path.unlink()
                except OSError:
                    pass


_installed: PanelLog | None = None


def install(data_dir: Path | None) -> PanelLog:
    """Attach once to the root logger (and uvicorn's error logger)."""
    global _installed
    if _installed is not None:
        return _installed
    handler = PanelLog(Path(data_dir) / "logs" if data_dir else None)
    root = logging.getLogger()
    root.addHandler(handler)
    if root.level > logging.INFO or root.level == logging.NOTSET:
        root.setLevel(logging.INFO)
    for name in ("uvicorn", "uvicorn.error"):
        target = logging.getLogger(name)
        if not target.propagate and handler not in target.handlers:
            target.addHandler(handler)
    _installed = handler
    return handler


def current() -> PanelLog | None:
    return _installed
