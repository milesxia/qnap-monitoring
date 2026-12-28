from __future__ import annotations

import re
import time

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.auth.dependencies import current_user
from app.services import history_policy

router = APIRouter(prefix="/api/history", tags=["history"])

RANGES = {
    "1h": 3600,
    "6h": 6 * 3600,
    "24h": 24 * 3600,
    "7d": 7 * 86400,
    "30d": 30 * 86400,
}

# Keep the public single-metric API, but map storage back to the exact V8.17
# shared-folder summary source instead of the temporary V9 statfs metric.
STANDARD = {
    "cpu": ("qnap_host_cpu_usage_percent", {"cpu": "total"}, "%"),
    "memory": ("qnap_host_memory_used_percent", None, "%"),
    "network_rx": ("qnap_host_network_primary_receive_bytes_per_second", None, "B/s"),
    "network_tx": ("qnap_host_network_primary_transmit_bytes_per_second", None, "B/s"),
    "storage": ("qnap_shared_folder_summary_used_percent", {"volume": "all"}, "%"),
    "system_temp": ("qnap_system_system_temperature_celsius", None, "°C"),
    "cpu_temp": ("qnap_system_cpu_temperature_celsius", None, "°C"),
}


def volume_title(labels: dict[str, str], index: int) -> str:
    """The volume's own name, or its number: CACHEDEV1_DATA is volume 1."""
    name = labels.get("name", "")
    number = re.search(r"(\d+)_DATA$", labels.get("volume", ""))
    return name if name not in ("", "-") else f"数据卷 {number.group(1) if number else index}"


def _range_bounds(range_key: str) -> tuple[int, int]:
    end_ts = int(time.time())
    return end_ts - RANGES[range_key], end_ts


def _single(db, key: str, metric: str, labels: dict[str, str] | None, unit: str, title: str, start_ts: int, end_ts: int):
    return {
        "key": key,
        "metric": metric,
        "title": title,
        "unit": unit,
        "labels": labels or {},
        "points": db.query(metric, start_ts, end_ts, labels, max_points=900),
    }


def _multi(db, metric: str, unit: str, start_ts: int, end_ts: int, title_builder, required_labels=None, max_series=32):
    rows = db.query_series(
        metric,
        start_ts,
        end_ts,
        required_labels=required_labels,
        max_points=700,
        max_series=max_series,
    )
    result = []
    for index, row in enumerate(rows, 1):
        labels = row.get("labels", {})
        result.append(
            {
                "key": f"{metric}:{index}",
                "metric": metric,
                "title": title_builder(labels, index),
                "unit": unit,
                "labels": labels,
                "points": row.get("points", []),
            }
        )
    return result




def _multi_metrics(db, specs, start_ts: int, end_ts: int, max_series_each: int = 16):
    result = []
    for metric, unit, label in specs:
        result.extend(
            _multi(
                db,
                metric,
                unit,
                start_ts,
                end_ts,
                lambda labels, index, label=label: " · ".join(
                    part for part in (labels.get("slot", ""), labels.get("model", "") or labels.get("interface", "") or labels.get("device", ""), label) if part
                ) or f"{label} {index}",
                required_labels={"is_expansion": "1"},
                max_series=max_series_each,
            )
        )
    return result

@router.get("/standard/{metric_key}")
def standard_history(
    metric_key: str,
    request: Request,
    range: str = Query(default="24h", pattern="^(1h|6h|24h|7d|30d)$"),
    user=Depends(current_user),
):
    spec = STANDARD.get(metric_key)
    if not spec:
        raise HTTPException(status_code=404, detail="未知的指标。")
    metric_name, labels, unit = spec
    start_ts, end_ts = _range_bounds(range)
    points = request.app.state.metrics_db.query(metric_name, start_ts, end_ts, labels, max_points=900)
    return {
        "metric": metric_key,
        "metric_name": metric_name,
        "unit": unit,
        "range": range,
        "recording": history_policy.enabled(request.app.state.app_db),
        "points": points,
    }


@router.get("/dashboard")
def dashboard_history(
    request: Request,
    range: str = Query(default="24h", pattern="^(1h|6h|24h|7d|30d)$"),
    user=Depends(current_user),
):
    """V9-native equivalent of the main V8.17 Grafana trend panels."""
    db = request.app.state.metrics_db
    start_ts, end_ts = _range_bounds(range)

    cpu_memory = [
        _single(db, "cpu", "qnap_host_cpu_usage_percent", {"cpu": "total"}, "%", "CPU 使用率", start_ts, end_ts),
        _single(db, "memory", "qnap_host_memory_used_percent", None, "%", "内存使用率", start_ts, end_ts),
    ]
    network = [
        _single(db, "network_rx", "qnap_host_network_primary_receive_bytes_per_second", None, "B/s", "下载", start_ts, end_ts),
        _single(db, "network_tx", "qnap_host_network_primary_transmit_bytes_per_second", None, "B/s", "上传", start_ts, end_ts),
    ]
    storage = [
        _single(
            db,
            "storage",
            "qnap_shared_folder_summary_used_percent",
            {"volume": "all"},
            "%",
            "共享文件夹占用",
            start_ts,
            end_ts,
        )
    ]
    storage.extend(_multi(db, "qnap_host_volume_used_percent", "%", start_ts, end_ts, lambda labels, index: volume_title(labels, index), max_series=16))
    temperatures = [
        _single(db, "cpu_temp", "qnap_system_cpu_temperature_celsius", None, "°C", "CPU 温度", start_ts, end_ts),
        _single(db, "system_temp", "qnap_system_system_temperature_celsius", None, "°C", "系统温度", start_ts, end_ts),
    ]
    temperatures.extend(
        _multi(
            db,
            "qnap_disk_temperature_celsius",
            "°C",
            start_ts,
            end_ts,
            lambda labels, index: "硬盘 " + (labels.get("disk_id") or str(index)) + (f" · {labels.get('disk_model')}" if labels.get("disk_model") else ""),
            max_series=32,
        )
    )
    fans = _multi(
        db,
        "qnap_fan_speed_rpm",
        "RPM",
        start_ts,
        end_ts,
        lambda labels, index: labels.get("fan_name") or f"风扇 {index}",
        max_series=32,
    )

    # V8.17 dynamic PCIe panels. Device acquisition remains in the existing
    # PCIe exporter; only devices with is_expansion=1 create visible series.
    pcie_gpu = _multi_metrics(
        db,
        [
            ("qnap_pcie_gpu_utilization_percent", "%", "GPU"),
            ("qnap_pcie_accelerator_utilization_percent", "%", "AI"),
            ("qnap_pcie_accelerator_memory_usage_percent", "%", "AI MEM"),
            ("qnap_pcie_gpu_memory_usage_percent", "%", "显存"),
            ("qnap_pcie_gpu_encoder_percent", "%", "编码器"),
            ("qnap_pcie_gpu_decoder_percent", "%", "解码器"),
        ],
        start_ts,
        end_ts,
    )
    pcie_temperature = _multi_metrics(
        db,
        [
            ("qnap_pcie_gpu_temperature_celsius", "°C", "温度"),
            ("qnap_pcie_sensor_temperature_celsius", "°C", "温度"),
        ],
        start_ts,
        end_ts,
    )
    pcie_fan_percent = _multi_metrics(
        db,
        [("qnap_pcie_gpu_fan_percent", "%", "风扇")],
        start_ts,
        end_ts,
    )
    pcie_power = _multi_metrics(
        db,
        [
            ("qnap_pcie_gpu_power_watts", "W", "功耗"),
            ("qnap_pcie_sensor_power_watts", "W", "功耗"),
        ],
        start_ts,
        end_ts,
    )
    pcie_nic = _multi_metrics(
        db,
        [
            ("qnap_pcie_nic_receive_bits_per_second", "bit/s", "下载"),
            ("qnap_pcie_nic_transmit_bits_per_second", "bit/s", "上传"),
        ],
        start_ts,
        end_ts,
    )
    pcie_storage = _multi_metrics(
        db,
        [
            ("qnap_pcie_storage_read_bytes_per_second", "B/s", "读取"),
            ("qnap_pcie_storage_write_bytes_per_second", "B/s", "写入"),
        ],
        start_ts,
        end_ts,
    )

    return {
        "range": range,
        "recording": history_policy.enabled(request.app.state.app_db),
        "groups": {
            "cpu_memory": cpu_memory,
            "network": network,
            "storage": storage,
            "temperatures": temperatures,
            "fans": fans,
            "pcie_gpu": pcie_gpu,
            "pcie_temperature": pcie_temperature,
            "pcie_fan_percent": pcie_fan_percent,
            "pcie_power": pcie_power,
            "pcie_nic": pcie_nic,
            "pcie_storage": pcie_storage,
        },
    }
