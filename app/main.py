from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api import auth, dashboard, history, system, users
from app.collectors.manager import CollectorManager
from app.config import settings
from app.storage.app_db import AppDB
from app.storage.metrics_db import MetricsDB


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    app.state.config = settings
    app.state.app_db = AppDB(settings.app_db, settings.default_mode, settings.admin_user, settings.admin_password)
    app.state.metrics_db = MetricsDB(settings.metrics_db, settings.raw_retention_hours, settings.retention_days)
    app.state.app_db.cleanup_sessions()
    app.state.collectors = CollectorManager(
        app.state.metrics_db,
        lambda: app.state.app_db.get_setting("mode", settings.default_mode),
    )
    await app.state.collectors.start()
    yield
    await app.state.collectors.stop()


app = FastAPI(title="QNAP Monitoring", version=settings.version, lifespan=lifespan, docs_url=None, redoc_url=None)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/health")
def health():
    return {"ok": True, "version": settings.version}


app.include_router(auth.router)
app.include_router(dashboard.router)
app.include_router(history.router)
app.include_router(system.router)
app.include_router(users.router)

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
