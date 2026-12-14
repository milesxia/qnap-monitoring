from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.auth.dependencies import current_user, require_role
from app.config import settings

router = APIRouter(prefix="/api/system", tags=["system"])


class ModeBody(BaseModel):
    mode: str = Field(pattern="^(lite|full)$")


class SettingsBody(BaseModel):
    device_name: str = Field(min_length=1, max_length=80)


@router.get("/status")
def status(request: Request, user=Depends(current_user)):
    mode = request.app.state.app_db.get_setting("mode", "lite")
    return {
        "version": settings.version,
        "mode": mode,
        "recording": mode == "full",
        "device_name": request.app.state.app_db.get_setting("device_name", settings.hostname),
        "metrics_db": request.app.state.metrics_db.stats(),
        "retention_days": settings.retention_days,
        "raw_retention_hours": settings.raw_retention_hours,
        "legacy_data": {
            "grafana_exists": (settings.data_dir / "grafana").exists(),
            "prometheus_exists": (settings.data_dir / "prometheus").exists(),
        },
        "server_time": int(time.time()),
    }


@router.put("/mode")
def change_mode(body: ModeBody, request: Request, user=Depends(require_role("operator"))):
    previous = request.app.state.app_db.get_setting("mode", "lite")
    request.app.state.app_db.set_setting("mode", body.mode)
    if body.mode == "full":
        request.app.state.metrics_db.ensure_initialized()
    request.app.state.app_db.audit(user, "change_mode", {"from": previous, "to": body.mode})
    return {"mode": body.mode, "recording": body.mode == "full"}


@router.put("/settings")
def update_settings(body: SettingsBody, request: Request, user=Depends(require_role("operator"))):
    request.app.state.app_db.set_setting("device_name", body.device_name.strip())
    request.app.state.app_db.audit(user, "update_settings", {"device_name": body.device_name.strip()})
    return {"device_name": body.device_name.strip()}


@router.get("/diagnostics")
async def diagnostics(request: Request, user=Depends(require_role("operator"))):
    import asyncio
    from app.services.system_diagnostics import collect
    return await asyncio.to_thread(collect)


class NetworkBody(BaseModel):
    proxy_url: str | None = Field(default=None, max_length=512)
    keep_proxy: bool = False
    scopes: list[str] = Field(default_factory=list, max_length=8)
    mirror_mode: str = Field(default="native", pattern="^(native|fallback|force)$")
    default_mirror_id: str = Field(default="", max_length=80)


class ProxyTestBody(BaseModel):
    proxy_url: str | None = Field(default=None, max_length=512)


def _network_error(exc) -> HTTPException:
    return HTTPException(status_code=422, detail={"code": exc.code, "message": exc.message})


@router.get("/network")
def network_settings(user=Depends(require_role("admin"))):
    from app.services import outbound_proxy
    return outbound_proxy.public_settings()


@router.put("/network")
def save_network_settings(body: NetworkBody, request: Request, user=Depends(require_role("admin"))):
    from app.services import outbound_proxy
    from app.services.registry_mirrors import RegistryMirrorCatalog, RegistryMirrorError

    catalog = RegistryMirrorCatalog(settings.app_db)

    def exists(mirror_id: str) -> bool:
        try:
            catalog.get(mirror_id)
            return True
        except RegistryMirrorError:
            return False

    try:
        result = outbound_proxy.save(proxy_url=body.proxy_url, keep_proxy=body.keep_proxy, scopes=body.scopes, mirror_mode=body.mirror_mode, default_mirror_id=body.default_mirror_id, mirror_exists=exists)
    except outbound_proxy.NetworkSettingsError as exc:
        raise _network_error(exc) from exc
    request.app.state.app_db.audit(user, "update_network_settings", {"proxy_configured": result["proxy_configured"], "scopes": result["scopes"], "mirror_mode": result["mirror_mode"], "default_mirror_id": result["default_mirror_id"]})
    return result


@router.post("/network/test")
async def test_network_proxy(body: ProxyTestBody, user=Depends(require_role("admin"))):
    import asyncio
    from app.services import outbound_proxy
    try:
        return await asyncio.to_thread(outbound_proxy.test_proxy, body.proxy_url or None)
    except outbound_proxy.NetworkSettingsError as exc:
        raise _network_error(exc) from exc


def _panel_log():
    from app.services import panel_log
    log = panel_log.current()
    if log is None:
        raise HTTPException(status_code=503, detail={"code": "log_unavailable", "message": "The run log is not available"})
    return log


@router.get("/logs")
def run_log(
    level: str = Query(default="", max_length=10),
    source: str = Query(default="", max_length=20),
    q: str = Query(default="", max_length=200),
    since_id: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=3000),
    user=Depends(require_role("admin")),
):
    from app.services import panel_log
    return {"items": _panel_log().query(level=level, source=source, text=q, since_id=since_id, limit=limit), "sources": [key for key, _ in panel_log.SOURCES] + ["system"]}


@router.get("/logs/export")
def export_run_log(request: Request, user=Depends(require_role("admin"))):
    from fastapi.responses import Response
    stamp = time.strftime("%Y%m%d-%H%M", time.localtime())
    return Response(content=_panel_log().export_text(), media_type="text/plain; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="qnap-monitoring-log-{stamp}.txt"', "Cache-Control": "private, no-store"})


@router.delete("/logs")
def clear_run_log(request: Request, user=Depends(require_role("admin"))):
    _panel_log().clear()
    request.app.state.app_db.audit(user, "clear_run_log", {})
    return {"cleared": True}


@router.get("/mounts")
async def mounts(request: Request, user=Depends(require_role("admin"))):
    """The panel's own mounts and whether each Compose project's files are reachable."""
    import asyncio
    from app.services.mount_inspection import inspect
    state = request.app.state
    return await asyncio.to_thread(inspect, getattr(state, "docker_engine", None), getattr(state, "compose_discovery", None))


def update_checker(request: Request):
    from app.services.update_check import UpdateChecker
    checker = getattr(request.app.state, "update_checker", None)
    if checker is None:
        checker = request.app.state.update_checker = UpdateChecker(settings.version)
    return checker


@router.get("/update-check")
def update_check(request: Request, refresh: bool = False, user=Depends(require_role("admin"))):
    """Whether Docker Hub has a newer image; administrators only."""
    return update_checker(request).status(refresh=refresh)
