"""Tells administrators when Docker Hub has a newer image of the panel.

Only the public tag list of the image repository is read; nothing about the
installation is sent. The answer is cached, failures are cached for a shorter
time, and QNAP_UPDATE_CHECK=false turns the check off. There is no
self-update: the administrator recreates the container with the new tag.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable

from app.services import host_network

REPOSITORY = "milesxia/qnap-monitoring"
TAGS_URL = f"https://hub.docker.com/v2/repositories/{REPOSITORY}/tags?page_size=100&ordering=last_updated"
TAGS_PAGE = f"https://hub.docker.com/r/{REPOSITORY}/tags"
CACHE_SECONDS = 6 * 3600
ERROR_CACHE_SECONDS = 30 * 60
REFRESH_MIN_SECONDS = 60
MAX_RESPONSE_BYTES = 1024 * 1024
_TAG = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-(alpha|beta|rc)\.(\d+))?$")
_STAGES = {"alpha": 0, "beta": 1, "rc": 2, None: 3}


def parse_version(text: str) -> tuple[int, int, int, int, int] | None:
    match = _TAG.match(str(text or "").strip())
    if not match:
        return None
    major, minor, patch, stage, number = match.groups()
    return int(major), int(minor), int(patch), _STAGES[stage], int(number or 0)


def newest(tags: list[str], current: str) -> str | None:
    """Newest tag above `current`. Pre-releases count only while the current
    version is itself a pre-release."""
    mine = parse_version(current)
    if mine is None:
        return None
    allow_pre = mine[3] < 3
    best, best_key = None, mine
    for tag in tags:
        key = parse_version(tag)
        if key is None or (key[3] < 3 and not allow_pre):
            continue
        if key > best_key:
            best, best_key = tag, key
    return best


def enabled_from_environment() -> bool:
    return os.environ.get("QNAP_UPDATE_CHECK", "true").strip().lower() not in {"0", "false", "no", "off"}


def fetch_tags(timeout: float = 5.0) -> list[str]:
    request = urllib.request.Request(TAGS_URL, headers={"Accept": "application/json", "User-Agent": "qnap-monitoring-update-check"})
    from app.services import outbound_proxy
    opener = urllib.request.build_opener(outbound_proxy.handler("update_check"), *host_network.handlers())
    with opener.open(request, timeout=timeout) as response:  # noqa: S310 - fixed https URL
        body = response.read(MAX_RESPONSE_BYTES + 1)
    if len(body) > MAX_RESPONSE_BYTES:
        raise ValueError("response too large")
    results = json.loads(body.decode("utf-8")).get("results") or []
    return [item["name"] for item in results if isinstance(item, dict) and isinstance(item.get("name"), str)]


class UpdateChecker:
    def __init__(self, current: str, *, enabled: bool | None = None, fetch: Callable[[], list[str]] = fetch_tags,
                 clock: Callable[[], float] = time.time):
        self.current = current
        self.enabled = enabled_from_environment() if enabled is None else enabled
        self._fetch = fetch
        self._clock = clock
        self._lock = threading.Lock()
        self._result: dict[str, Any] | None = None
        self._expires = 0.0

    def status(self, refresh: bool = False) -> dict[str, Any]:
        base = {"enabled": self.enabled, "current": self.current, "repository": REPOSITORY, "tags_url": TAGS_PAGE}
        if not self.enabled:
            return {**base, "latest": None, "update_available": False, "checked_at": None, "error": None}
        with self._lock:
            now = self._clock()
            fresh_enough = self._result is not None and now - self._result["checked_at"] < REFRESH_MIN_SECONDS
            if self._result is not None and now < self._expires and (not refresh or fresh_enough):
                return {**base, **self._result}
            try:
                latest = newest(self._fetch(), self.current)
                self._result = {"latest": latest, "update_available": latest is not None, "checked_at": int(now), "error": None}
                self._expires = now + CACHE_SECONDS
            except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError):
                self._result = {"latest": None, "update_available": False, "checked_at": int(now), "error": "unreachable"}
                self._expires = now + ERROR_CACHE_SECONDS
            return {**base, **self._result}
