from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.auth.dependencies import current_user

router = APIRouter(prefix="/api/history", tags=["history"])

RANGES = {
    "1h": 3600,
    "6h": 6 * 3600,
    "24h": 24 * 3600,
    "7d": 7 * 86400,
    "30d": 30 * 86400,
}

STANDARD = {
    "cpu": ("qnap_host_cpu_usage_percent", {"cpu": "total"}, "%"),
    "memory": ("qnap_host_memory_used_percent", None, "%"),
    "network_rx": ("qnap_host_network_primary_receive_bytes_per_second", None, "B/s"),
    "network_tx": ("qnap_host_network_primary_transmit_bytes_per_second", None, "B/s"),
    "storage": ("qnap_host_disk_used_percent", None, "%"),
    "system_temp": ("qnap_system_system_temperature_celsius", None, "°C"),
    "cpu_temp": ("qnap_system_cpu_temperature_celsius", None, "°C"),
}


@router.get("/standard/{metric_key}")
def standard_history(
    metric_key: str,
    request: Request,
    range: str = Query(default="24h", pattern="^(1h|6h|24h|7d|30d)$"),
    user=Depends(current_user),
):
    spec = STANDARD.get(metric_key)
    if not spec:
        raise HTTPException(status_code=404, detail="unknown metric")
    metric_name, labels, unit = spec
    end_ts = int(time.time())
    start_ts = end_ts - RANGES[range]
    points = request.app.state.metrics_db.query(metric_name, start_ts, end_ts, labels, max_points=900)
    return {
        "metric": metric_key,
        "metric_name": metric_name,
        "unit": unit,
        "range": range,
        "recording": request.app.state.app_db.get_setting("mode", "lite") == "full",
        "points": points,
    }
