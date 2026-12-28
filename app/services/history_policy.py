"""Whether the panel keeps history, and for how long.

Replaces the old Lite/Full mode. History is on by default; both values can be
changed under 设置 › 监控与历史 and take effect at once.
"""
from __future__ import annotations

from typing import Any

from app.config import settings

ENABLED_KEY = "history_enabled"
DAYS_KEY = "history_retention_days"
MIN_DAYS, MAX_DAYS = 1, 365


def enabled(app_db: Any) -> bool:
    return app_db.get_setting(ENABLED_KEY, "1") != "0"


def retention_days(app_db: Any) -> int:
    try:
        days = int(app_db.get_setting(DAYS_KEY, str(settings.retention_days)))
    except (TypeError, ValueError):
        days = settings.retention_days
    return max(MIN_DAYS, min(MAX_DAYS, days))


def save(app_db: Any, metrics_db: Any, *, on: bool | None = None, days: int | None = None) -> dict[str, Any]:
    if on is not None:
        app_db.set_setting(ENABLED_KEY, "1" if on else "0")
        if on:
            metrics_db.ensure_initialized()
    if days is not None:
        app_db.set_setting(DAYS_KEY, str(max(MIN_DAYS, min(MAX_DAYS, int(days)))))
    metrics_db.retention_days = retention_days(app_db)
    return {"recording": enabled(app_db), "retention_days": metrics_db.retention_days}
