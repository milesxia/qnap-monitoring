"""Hourly clean-up of records that otherwise only ever grow (EVALUATION.md ST2).

Plain SQL against the panel's own databases; a table that does not exist yet
(a feature never used) is skipped. Only finished records are removed: pending
notifications and running jobs are never touched.
"""
from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
from contextlib import asynccontextmanager, closing
from pathlib import Path
from typing import Any, Callable

from app.services.loop_guard import LoopGuard
from app.storage.migration_backup import prune_backups

LOG = logging.getLogger("qnap.housekeeping")
DAY = 86400
KEEP_DAYS = 180
SECURITY_AUDIT_DAYS = 365
IDENTITY_HISTORY_PER_CARD = 200

# (table, condition on a cut-off timestamp)
APP_DB_RULES = (
    ("audit_logs", "created_at<?"),
    ("notification_deliveries", "status IN ('delivered','failed') AND created_at<?"),
    ("automation_schedule_runs", "finished_at IS NOT NULL AND finished_at<?"),
    ("automation_update_runs", "finished_at IS NOT NULL AND finished_at<?"),
)


BATCH = 5000


def _delete_batched(db: sqlite3.Connection, table: str, condition: str, params: tuple, batch: int) -> int:
    """Delete in batches, committing each, so other writers never wait long."""
    total = 0
    while True:
        with db:
            count = db.execute(f"DELETE FROM {table} WHERE rowid IN (SELECT rowid FROM {table} WHERE {condition} LIMIT ?)",
                               (*params, batch)).rowcount
        total += count
        if count < batch:
            return total


def prune_app_db(path: Path, now: int, keep_days: int = KEEP_DAYS, per_card: int = IDENTITY_HISTORY_PER_CARD,
                 batch: int = BATCH) -> dict[str, int]:
    removed: dict[str, int] = {}
    if not Path(path).exists():
        return removed
    cutoff = int(now) - keep_days * DAY
    with closing(sqlite3.connect(path, timeout=20)) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table, condition in APP_DB_RULES:
            if table in tables:
                removed[table] = _delete_batched(db, table, condition, (cutoff,), batch)
        if "navigation_container_identity_history" in tables:
            # Each card keeps its newest records; a container that is recreated daily stays bounded.
            removed["navigation_container_identity_history"] = _delete_batched(
                db, "navigation_container_identity_history",
                """history_id IN (SELECT history_id FROM (
                     SELECT history_id, ROW_NUMBER() OVER (PARTITION BY node_id, card_id ORDER BY history_id DESC) AS rank
                     FROM navigation_container_identity_history) WHERE rank>?)""", (per_card,), batch)
    return {table: count for table, count in removed.items() if count}


class Housekeeping:
    def __init__(self, app_db: Path, security_store: Callable[[], Any] = lambda: None, interval: float = 3600.0,
                 first_delay: float = 300.0):
        self.app_db = Path(app_db)
        self.security_store = security_store
        self.interval = interval
        self.first_delay = first_delay
        self.loop_guard = LoopGuard(LOG, "Housekeeping")
        self.last_run: dict[str, Any] = {}
        self._task: asyncio.Task | None = None

    def run_once(self, now: int | None = None) -> dict[str, int]:
        now = int(now if now is not None else time.time())
        removed = prune_app_db(self.app_db, now)
        store = self.security_store()
        if store is not None:
            count = store.prune_audit(now - SECURITY_AUDIT_DAYS * DAY)
            if count:
                removed["sc_audit"] = count
        backups = prune_backups(self.app_db.parent)
        if backups:
            removed["migration_backups"] = len(backups)
        if removed:
            LOG.info("Housekeeping removed old records: %s", removed)
        self.last_run = {"at": now, "removed": removed}
        return removed

    async def run_forever(self) -> None:
        await asyncio.sleep(self.first_delay)
        while True:
            try:
                await asyncio.to_thread(self.run_once)
            except Exception as exc:
                self.loop_guard.failed(exc)
            await asyncio.sleep(self.interval)

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self.run_forever(), name="qnap-housekeeping")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None


def install(app: Any, settings: Any) -> None:
    previous = app.router.lifespan_context

    def security_store():
        center = getattr(app.state, "security_center", None)
        return getattr(center, "store", None)

    @asynccontextmanager
    async def lifespan(application):
        async with previous(application):
            service = Housekeeping(settings.app_db, security_store)
            application.state.housekeeping = service
            service.start()
            try:
                yield
            finally:
                await service.stop()

    app.router.lifespan_context = lifespan
