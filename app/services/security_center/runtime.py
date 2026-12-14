"""Additive T07.2 lifecycle integration; no worker or restore scheduler is added."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from .backup import runtime_lock
from .common import SecurityError
from .middleware import SecurityAuditMiddleware, allowed_origins_from_env
from .store import SecurityStore


LOG = logging.getLogger("qnap.security.runtime")


class SecurityCenter:
    def __init__(self, data_dir: Path, app_db: Path):
        self.data_dir = Path(data_dir)
        self.app_db = Path(app_db)
        self.store = SecurityStore(self.data_dir)
        self.imports = None
        self.imports_error = None
        self.upload_slots = asyncio.Semaphore(2)

    def attach_imports(self):
        # Import only after the existing AppDB/navigation initialization has
        # completed. Its schema remains owned by the established modules.
        from .importing import ImportManager
        self.imports = ImportManager(self.store, self.app_db)


def capabilities_for(app) -> dict:
    center = getattr(app.state, "security_center", None)
    imports_ready = center is not None and center.imports is not None
    return {
        "module": "T07.2", "package_state": "generated",
        "security_store_ready": center is not None,
        "imports_ready": imports_ready,
        "module_error": getattr(app.state, "security_center_error", None),
        "imports_error": getattr(center, "imports_error", None),
        "audit": {"http_mutations": center is not None,
                  "integrity_model": "local_hmac_chain",
                  "last_error": getattr(app.state, "security_audit_last_error", None),
                  "async_job_completion": "requires_explicit_publisher_hooks"},
        "origin_policy": {"mode": "same_origin_or_explicit_allowlist",
                          "configuration_error": bool(getattr(app.state, "security_origin_policy_error", False))},
        "imports": {
            "qnap_monitoring_navigation_v1": "available" if imports_ready else "unavailable",
            "sun_panel_config_schema_v1": "available" if imports_ready else "unavailable",
            "sun_panel_v2_zip": "awaiting_documented_sample",
            "sun_panel_full_backup": "awaiting_documented_sample",
            "docker_panel_schema4": "available" if imports_ready else "unavailable",
            "docker_panel_2_3_1": "available" if imports_ready else "unavailable",
            "docker_panel_2_3_0": "schema4_only_unverified_without_v2_3_0_sample",
            "migration_profiles": "available" if imports_ready else "unavailable",
            "source_credentials": "not_imported_reentry_required",
            "multiple_files": True, "preview_before_commit": True,
            "max_upload_bytes": 20 * 1024 * 1024, "max_batch_files": 8,
            "max_batch_upload_bytes": 64 * 1024 * 1024,
        },
        "native_backup": {"inventory": "admin_api", "backup": "admin_api_online",
                          "restore": "admin_api_restart_or_offline_cli", "password_encryption_required": True,
                          "container_volume_contents": "outside_scope"},
        "frontend": {"desktop": "T08.1", "mobile_tablet": "T08.2", "selection_before_implementation": True},
    }


def install_security_center(app, settings) -> None:
    """Call after T07.1's final lifespan assignment, before ASGI starts."""
    if getattr(app.state, "security_center_installed", False):
        return
    app.state.security_center_installed = True
    app.state.security_center = None
    app.state.security_center_error = "not_started"
    app.state.security_audit_last_error = None
    allowed, malformed = allowed_origins_from_env()
    app.state.security_origin_policy_error = malformed
    app.add_middleware(SecurityAuditMiddleware, owner=app, allowed_origins=allowed,
                       origin_configuration_error=malformed)
    previous_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def secured_lifespan(application):
        # Lock acquisition/journal inspection precede every old DB, collector,
        # scheduler and integration worker. An interrupted restore stops startup.
        # A restore requested from the settings page runs here, while nothing
        # has opened a database yet (the web process restarted for it).
        from .online_restore import run_pending
        await asyncio.to_thread(run_pending, Path(settings.data_dir))
        with runtime_lock(Path(settings.data_dir)) as root:
            center = None
            try:
                center = SecurityCenter(root, Path(settings.app_db))
                await asyncio.to_thread(center.store.audit, actor="system", role="system", action="security.lifecycle",
                                        result="starting", detail={"scope": "runtime"})
                application.state.security_center = center
                application.state.security_center_error = None
            except Exception as exc:
                application.state.security_center = None
                application.state.security_center_error = exc.code if isinstance(exc, SecurityError) else "security_store_unavailable"
                center = None
                LOG.error("security_center_start_unavailable")
            try:
                async with previous_lifespan(application) as previous_state:
                    if center is not None:
                        try:
                            await asyncio.to_thread(center.attach_imports)
                        except Exception as exc:
                            center.imports = None
                            center.imports_error = exc.code if isinstance(exc, SecurityError) else "import_bridge_unavailable"
                            LOG.error("security_import_bridge_unavailable")
                    yield previous_state
            finally:
                # T06.3's known lazy dispatcher has no lifespan stop hook in
                # the supplied source. Stop it after all old producers stop
                # and while the runtime maintenance lock is still held.
                notification_manager = getattr(application.state, "notification_manager", None)
                notification_worker = getattr(notification_manager, "_worker_task", None)
                if isinstance(notification_worker, asyncio.Task) and not notification_worker.done():
                    notification_worker.cancel()
                    await asyncio.gather(notification_worker, return_exceptions=True)
                if center is not None:
                    try:
                        await asyncio.to_thread(center.store.audit, actor="system", role="system", action="security.lifecycle",
                                                result="stopped", detail={"scope": "runtime"})
                    except Exception:
                        LOG.error("security_center_shutdown_audit_unavailable")
                application.state.security_center = None
                application.state.security_center_error = "stopped"

    app.router.lifespan_context = secured_lifespan
