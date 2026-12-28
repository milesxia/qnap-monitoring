from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.auth.dependencies import current_user, require_role
from app.config import settings
from app.services import history_policy

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])
PCIE_INCLUDE = "pcie-include.txt"
_BDF = re.compile(r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]")


def _decorate(request: Request, data: dict) -> dict:
    data["recording"] = history_policy.enabled(request.app.state.app_db)
    data["device_name"] = request.app.state.app_db.get_setting("device_name", request.app.state.config.hostname)
    return data


@router.get("/summary")
async def summary(request: Request, user=Depends(current_user)):
    return _decorate(request, await request.app.state.collectors.summary())


@router.get("/recent")
async def recent(request: Request, user=Depends(current_user)):
    """The last ten minutes of the main figures, every five seconds, from memory."""
    return {"interval_seconds": 5, "points": list(request.app.state.collectors.recent)}


@router.get("/figures")
def figures(request: Request, user=Depends(current_user)):
    """The ways to count CPU and memory next to what QTS itself reports."""
    collectors = request.app.state.collectors
    return collectors.figures.describe(list(collectors.recent))


class FiguresBody(BaseModel):
    memory: str | None = None
    cpu: str | None = None


@router.put("/figures")
async def choose_figures(body: FiguresBody, request: Request, user=Depends(require_role("admin"))):
    collectors = request.app.state.collectors
    try:
        collectors.figures.choose(memory=body.memory, cpu=body.cpu)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="没有这种统计方式。") from exc
    if body.memory:
        await collectors.refresh_memory()  # the page shows the new figure at once, not five seconds later
    request.app.state.app_db.audit(user, "dashboard.figures",
                                   {key: value for key, value in (("memory", body.memory), ("cpu", body.cpu)) if value})
    return collectors.figures.describe(list(collectors.recent))


class CardsBody(BaseModel):
    bdfs: list[str] = Field(max_length=32)


@router.get("/pcie-cards")
def pcie_cards(user=Depends(current_user)):
    return {"bdfs": _chosen_cards()}


@router.put("/pcie-cards")
def choose_pcie_cards(body: CardsBody, request: Request, user=Depends(require_role("admin"))):
    """Devices someone says are cards; the collector reads the file at its next round, within 30 seconds."""
    bdfs = sorted({item.strip().lower() for item in body.bdfs})
    if any(not _BDF.fullmatch(item) for item in bdfs):
        raise HTTPException(status_code=422, detail="设备地址不正确。")
    path = settings.data_dir / PCIE_INCLUDE
    path.write_text("".join(f"{item}\n" for item in bdfs), encoding="utf-8")
    request.app.state.app_db.audit(user, "dashboard.pcie_cards", {"bdfs": bdfs})
    return {"bdfs": bdfs}


def _chosen_cards() -> list[str]:
    try:
        lines = (settings.data_dir / PCIE_INCLUDE).read_text(encoding="utf-8").split()
    except OSError:
        return []
    return [item for item in lines if _BDF.fullmatch(item)]


@router.post("/refresh")
async def refresh(request: Request, user=Depends(current_user)):
    """Force a new CPU/network sample and an immediate V8.17 memory-script sample."""
    try:
        data = await request.app.state.collectors.refresh_core()
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return _decorate(request, data)


@router.get("/metrics")
async def metrics(request: Request, user=Depends(current_user)):
    samples = await request.app.state.collectors.snapshot()
    return {
        "metrics": [
            {"name": sample.name, "labels": sample.labels, "value": sample.value}
            for sample in sorted(samples, key=lambda item: (item.name, sorted(item.labels.items())))
        ]
    }
