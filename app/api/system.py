from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException, Request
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
