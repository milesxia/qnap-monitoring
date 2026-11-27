from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path
from typing import Any


class NavigationIdentityMonitor:
    """Periodically reconcile Docker inventory so external recreations are detected.

    The monitor is read-only against Docker Engine. It updates only QNAP Monitoring's
    own navigation metadata and never edits third-party Compose/YAML files.
    """

    def __init__(self, engine: Any, database_path: Path | str, interval_seconds: int | None = None):
        self.engine = engine
        self.database_path = Path(database_path)
        if interval_seconds is None:
            try:
                interval_seconds = int(os.environ.get("QNAP_NAVIGATION_RECONCILE_SECONDS", "30"))
            except (TypeError, ValueError):
                interval_seconds = 30
        self.interval_seconds = max(15, min(int(interval_seconds), 600))
        self._task: asyncio.Task | None = None
        self._stop_event: asyncio.Event | None = None
        self._service = None
        self._state = "stopped"
        self._last_scan_at = 0
        self._last_result: dict[str, Any] = {}
        self._last_error: str | None = None

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        if not bool(getattr(self.engine, "enabled", False)):
            self._state = "disabled"
            return
        try:
            from app.services.navigation_reconciliation import NavigationReconciliation
            from app.storage.navigation_db import NavigationStore
            from app.storage.navigation_discovery_db import NavigationDiscoveryStore
            from app.storage.navigation_identity_db import NavigationIdentityStore

            navigation = NavigationStore(self.database_path)
            discovery = NavigationDiscoveryStore(self.database_path)
            identities = NavigationIdentityStore(self.database_path)
            self._service = NavigationReconciliation(discovery, navigation, identities)
        except Exception:
            self._state = "degraded"
            self._last_error = "identity_monitor_initialization_failed"
            return
        self._stop_event = asyncio.Event()
        self._state = "running"
        self._task = asyncio.create_task(self._run(), name="qnap-navigation-identity-monitor")

    async def stop(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()
        task = self._task
        if task is not None:
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._task = None
        self._stop_event = None
        if self._state != "disabled":
            self._state = "stopped"

    async def _run(self) -> None:
        assert self._stop_event is not None
        while not self._stop_event.is_set():
            try:
                await asyncio.to_thread(self._reconcile_once)
            except Exception:
                self._last_error = "identity_reconciliation_failed"
                self._state = "degraded"
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.interval_seconds)
            except asyncio.TimeoutError:
                continue
        self._state = "stopped"

    def _reconcile_once(self) -> None:
        if self._service is None:
            return
        result = self._service.reconcile(self.engine, apply=True, limit=200)
        self._last_scan_at = int(time.time())
        self._last_result = {
            "status": result.get("state", result.get("identity_reconciliation", {}).get("status", "unknown")),
            "count": int(result.get("count", 0) or 0),
            "inserted": int(result.get("inserted", 0) or 0),
            "updated": int(result.get("updated", 0) or 0),
            "marked_missing": int(result.get("marked_missing", 0) or 0),
            "identity_rebound": int(result.get("identity_reconciliation", {}).get("rebound", 0) or 0),
            "identity_ambiguous": int(result.get("identity_reconciliation", {}).get("ambiguous", 0) or 0),
        }
        if result.get("available") is False:
            self._state = "degraded"
            self._last_error = str(result.get("error", result.get("state", "docker_inventory_unavailable")))[:80]
        else:
            self._state = "running"
            self._last_error = None

    def healthcheck(self) -> dict[str, Any]:
        return {
            "state": self._state,
            "running": self._task is not None and not self._task.done(),
            "interval_seconds": self.interval_seconds,
            "last_scan_at": self._last_scan_at,
            "last_result": dict(self._last_result),
            "last_error": self._last_error,
            "docker_access": "read_only_inventory",
            "modifies_other_container_yaml": False,
        }
