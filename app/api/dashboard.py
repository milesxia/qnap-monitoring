from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.auth.dependencies import current_user

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("/summary")
async def summary(request: Request, user=Depends(current_user)):
    data = await request.app.state.collectors.summary()
    data["mode"] = request.app.state.app_db.get_setting("mode", "lite")
    data["device_name"] = request.app.state.app_db.get_setting("device_name", request.app.state.config.hostname)
    return data


@router.get("/metrics")
async def metrics(request: Request, user=Depends(current_user)):
    samples = await request.app.state.collectors.snapshot()
    return {
        "metrics": [
            {"name": sample.name, "labels": sample.labels, "value": sample.value}
            for sample in sorted(samples, key=lambda item: (item.name, sorted(item.labels.items())))
        ]
    }
