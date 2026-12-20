"""Keep a background loop alive through one bad round, and say why it failed.

A loop that lets one exception escape ends for good and nobody notices. Each
round is wrapped instead: the error is logged (the same kind of error at most
once per ``interval`` seconds, so a stuck database does not flood the log) and
kept for the status pages.
"""
from __future__ import annotations

import logging
import time
from typing import Any


class LoopGuard:
    def __init__(self, logger: logging.Logger, name: str, interval: float = 600.0, clock=time.time):
        self.logger = logger
        self.name = name
        self.interval = interval
        self.clock = clock
        self.last_error = ""
        self.last_error_at = 0
        self.failures = 0
        self._logged: dict[str, float] = {}

    def failed(self, exc: BaseException) -> None:
        now = self.clock()
        kind = f"{type(exc).__name__}: {str(exc)[:200]}"
        self.failures += 1
        self.last_error = kind[:300]
        self.last_error_at = int(now)
        if now - self._logged.get(kind, float("-inf")) >= self.interval:
            self._logged[kind] = now
            self.logger.error("%s failed (%d so far): %s", self.name, self.failures, kind, exc_info=exc)

    def status(self) -> dict[str, Any]:
        return {"failures": self.failures, "last_error": self.last_error, "last_error_at": self.last_error_at}
