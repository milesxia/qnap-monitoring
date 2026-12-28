from __future__ import annotations

import logging

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
import mimetypes

mimetypes.add_type("application/manifest+json", ".webmanifest")

from app.api import auth, dashboard, docker, history, system, users, compose
from app.api import notifications as notification_api
from app.api import integrations as integrations_api
from app.api import appearance as appearance_api
from app.api import security_center as security_center_api
from app.collectors.manager import CollectorManager
from app.services.host_figures import SETTING_KEY as FIGURES_KEY, HostFigures
from app.config import settings
from app.storage.app_db import AppDB
from app.storage.docker_db import DockerDB
from app.services import history_policy
from app.services.docker_tasks import DockerTaskManager
from app.services.module_registry import ModuleRegistry
from app.services.docker_engine import DockerEngineClient
from app.services.docker_container_ops import DockerContainerOperations
from app.services.docker_image_ops import DockerImageOperations
from app.services.docker_network_volume_ops import DockerNetworkVolumeOperations
from app.services.compose_discovery import ComposeProjectDiscovery
from app.services.compose_editor import ComposeProjectEditor
from app.services.compose_operations import ComposeProjectOperations
from app.services.compose_service_operations import ComposeServiceOperations
from app.services.compose_projects import ComposeProjectManager
from app.storage.metrics_db import MetricsDB
from app.api.navigation import router as navigation_router
from app.api.addressing import router as addressing_router
from app.api.navigation_discovery_state import router as navigation_discovery_state_router
from app.api.navigation_identity import router as navigation_identity_router
from app.api.automation import router as automation_router
from app.services.automation_scheduler import AutomationScheduler
from app.api.automation_updates import router as automation_updates_router
from app.services.automation_update_manager import AutomationUpdateManager


def first_start_banner(username: str, password: str) -> str:
    line = "=" * 64
    return "\n".join([
        line,
        "QNAP Monitoring: first start / 首次启动",
        f"  Username / 用户名:         {username}",
        f"  Initial password / 初始密码: {password}",
        "  You must change it at first sign-in. / 首次登录后必须修改。",
        "  Also saved in initial-admin-password.txt in the data folder",
        "  until it is changed. / 修改前也保存在数据目录的 initial-admin-password.txt。",
        line,
    ])


@asynccontextmanager
async def lifespan(app: FastAPI):
    # One clear line in the container log: which version is running.
    print(f"QNAP Monitoring {settings.version} starting (data folder: {settings.data_dir})", flush=True)
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    from app.services import panel_log
    panel_log.install(settings.data_dir)
    logging.getLogger("qnap.panel").info("QNAP Monitoring %s started", settings.version)
    app.state.config = settings
    app.state.app_db = AppDB(settings.app_db, settings.admin_user, settings.admin_password)
    if app.state.app_db.generated_password:
        print(first_start_banner(settings.admin_user, app.state.app_db.generated_password), flush=True)
    app.state.metrics_db = MetricsDB(settings.metrics_db, settings.raw_retention_hours, history_policy.retention_days(app.state.app_db))
    app.state.docker_db = DockerDB(settings.app_db)
    app.state.docker_tasks = DockerTaskManager(settings.app_db)
    app.state.docker_engine = DockerEngineClient.from_environment()
    app.state.docker_container_operations = DockerContainerOperations(app.state.docker_engine)
    app.state.docker_container_operations.register(app.state.docker_tasks)
    from app.services import outbound_proxy
    from app.services.registry_mirrors import RegistryMirrorCatalog
    outbound_proxy.configure(app.state.app_db, settings.data_dir)
    app.state.docker_image_operations = DockerImageOperations(app.state.docker_engine, RegistryMirrorCatalog(settings.app_db))
    app.state.docker_image_operations.register(app.state.docker_tasks)
    app.state.docker_network_volume_operations = DockerNetworkVolumeOperations(app.state.docker_engine)
    app.state.docker_network_volume_operations.register(app.state.docker_tasks)
    app.state.compose_discovery = ComposeProjectDiscovery.from_environment()
    app.state.compose_editor = ComposeProjectEditor.from_environment()
    app.state.compose_operations = ComposeProjectOperations.from_environment(app.state.docker_engine, app.state.compose_discovery, app.state.compose_editor)
    app.state.compose_operations.register(app.state.docker_tasks)
    app.state.compose_service_operations = ComposeServiceOperations.from_environment(app.state.compose_operations)
    app.state.compose_projects = ComposeProjectManager(app.state.docker_engine, app.state.compose_discovery, app.state.compose_editor, app.state.compose_operations)
    app.state.compose_projects.register(app.state.docker_tasks)
    app.state.compose_service_operations.register(app.state.docker_tasks)
    app.state.module_registry = ModuleRegistry()
    app.state.module_registry.register(
        "docker_database",
        start=app.state.docker_db.initialize,
        healthcheck=app.state.docker_db.schema_status,
        critical=True,
        metadata={"kind": "sqlite", "scope": "v11"},
    )
    app.state.module_registry.register(
        "docker_tasks",
        start=app.state.docker_tasks.start,
        stop=app.state.docker_tasks.stop,
        healthcheck=lambda: {"running": app.state.docker_tasks.running},
        dependencies=("docker_database",),
        critical=True,
        metadata={"kind": "background-worker", "workers": 1},
    )
    app.state.module_registry.register(
        "docker_engine",
        start=app.state.docker_engine.start,
        stop=app.state.docker_engine.stop,
        healthcheck=app.state.docker_engine.configuration_status,
        dependencies=("docker_database",),
        critical=False,
        metadata={"kind": "docker-engine", "transport": "unix-socket", "access": "read-only"},
    )
    app.state.app_db.cleanup_sessions()
    app.state.collectors = CollectorManager(
        app.state.metrics_db,
        lambda: history_policy.enabled(app.state.app_db),
        HostFigures(lambda: app.state.app_db.get_setting(FIGURES_KEY, ""), lambda text: app.state.app_db.set_setting(FIGURES_KEY, text)),
    )
    await app.state.module_registry.start_all()
    try:
        await app.state.collectors.start()
        yield
    finally:
        try:
            await app.state.collectors.stop()
        finally:
            await app.state.module_registry.stop_all()


app = FastAPI(title="QNAP Monitoring", version=settings.version, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url="/openapi.json" if settings.openapi_enabled else None)

_qnap_original_lifespan_context = app.router.lifespan_context

@asynccontextmanager
async def _qnap_automation_lifespan(app):
    async with _qnap_original_lifespan_context(app):
        scheduler = None
        try:
            scheduler = AutomationScheduler.from_app(app)
            app.state.automation_scheduler = scheduler
            await scheduler.start()
        except Exception as exc:
            app.state.automation_scheduler = None
            app.state.automation_scheduler_error = type(exc).__name__
        try:
            yield
        finally:
            if scheduler is not None:
                await scheduler.stop()

app.router.lifespan_context = _qnap_automation_lifespan


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    # The admin's home-settings page shows the home page in a same-origin frame.
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers.setdefault("Content-Security-Policy", "frame-ancestors 'self'")
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    # API answers are never cached unless a route opts in (icons, wallpapers).
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


@app.get("/api/health")
def health():
    return {"ok": True, "version": settings.version}


app.include_router(auth.router)
app.include_router(dashboard.router)
app.include_router(docker.router)
app.include_router(compose.router)
app.include_router(history.router)
app.include_router(system.router)
app.include_router(users.router)
from app.api import display as display_api  # noqa: E402
app.include_router(display_api.router)
from app.api import desktop as desktop_api  # noqa: E402
app.include_router(desktop_api.router)
app.include_router(appearance_api.router)
app.include_router(notification_api.router)
app.include_router(integrations_api.router)
app.include_router(security_center_api.router)
app.include_router(navigation_router)
app.include_router(addressing_router)
app.include_router(navigation_discovery_state_router)
app.include_router(navigation_identity_router)

app.include_router(automation_router)

app.include_router(automation_updates_router)

# T06.2 automation update manager integration
_qnap_t062_original_lifespan_context = app.router.lifespan_context
@asynccontextmanager
async def _qnap_t062_automation_update_lifespan(app):
    async with _qnap_t062_original_lifespan_context(app):
        manager = None
        try:
            manager = AutomationUpdateManager.from_app(app)
            manager.register(app.state.docker_tasks)
            app.state.automation_update_manager = manager
            await manager.start()
            app.state.automation_update_manager_error = None
        except Exception as exc:
            app.state.automation_update_manager = None
            app.state.automation_update_manager_error = type(exc).__name__
        try:
            yield
        finally:
            if manager is not None:
                await manager.stop()
app.router.lifespan_context = _qnap_t062_automation_update_lifespan


# QNAP_MONITORING_T071_INTEGRATIONS
_qnap_t071_original_lifespan_context = app.router.lifespan_context

@asynccontextmanager
async def _qnap_t071_integration_lifespan(app):
    async with _qnap_t071_original_lifespan_context(app):
        integration_manager = None

        async def _qnap_t071_notify(event_type, payload):
            from app.services.notification_manager import NotificationManager
            notification_manager = getattr(app.state, "notification_manager", None)
            if notification_manager is None:
                notification_manager = NotificationManager(settings.app_db, settings.data_dir)
                app.state.notification_manager = notification_manager
            notification_manager.ensure_worker()
            await notification_manager.emit(event_type, payload)

        try:
            from app.services.integration_engine.manager import IntegrationManager
            integration_manager = IntegrationManager(
                settings.data_dir,
                local_qnap_provider=lambda: app.state.collectors.summary(),
                event_callback=_qnap_t071_notify,
            )
            app.state.integration_manager = integration_manager
            await integration_manager.start()
            app.state.integration_manager_error = None
        except Exception as exc:
            app.state.integration_manager = None
            app.state.integration_manager_error = type(exc).__name__

        try:
            yield
        finally:
            if integration_manager is not None:
                await integration_manager.stop()

app.router.lifespan_context = _qnap_t071_integration_lifespan

# QNAP_MONITORING_T072_SECURITY_CENTER
from app.services.security_center.runtime import install_security_center
install_security_center(app, settings)
# QNAP_MONITORING_T07_REPAIR_REMOTE_NODES
from app.api import remote_nodes as remote_nodes_api
from app.services.remote_nodes.audit_api import router as remote_audit_router
from app.services.remote_nodes.runtime import install_remote_nodes
app.include_router(remote_nodes_api.router)
app.include_router(remote_audit_router)
install_remote_nodes(app, settings)
from app.api import auto_cards as auto_cards_api
auto_cards_api.install(app, settings)
desktop_api.install_container_status(app)
notification_api.install_chat_control(app)
from app.services import housekeeping as housekeeping_service  # noqa: E402
housekeeping_service.install(app, settings)
from app.api import home_settings as home_settings_api
app.include_router(home_settings_api.router)

# SPA fallback stays last: GET /{path:path} matches every path, so any API
# GET route registered after it (remote nodes, agent job polling, audit
# export) would be answered by the fallback with 404 instead.
frontend = settings.frontend_dir
assets = frontend / "assets"
if assets.exists():
    app.mount("/assets", StaticFiles(directory=assets), name="assets")


@app.get("/")
def index():
    index_file = frontend / "index.html"
    if not index_file.exists():
        return JSONResponse(status_code=503, content={"detail": "frontend not built"})
    return FileResponse(index_file)


@app.get("/{path:path}")
def spa(path: str):
    if path.startswith("api/"):
        return JSONResponse(status_code=404, content={"detail": "not found"})
    candidate = frontend / path
    if candidate.is_file() and frontend in candidate.resolve().parents:
        return FileResponse(candidate)
    index_file = frontend / "index.html"
    if not index_file.exists():
        return JSONResponse(status_code=503, content={"detail": "frontend not built"})
    return FileResponse(index_file)
