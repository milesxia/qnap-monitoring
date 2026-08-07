#!/usr/bin/env python3
from __future__ import annotations

import compileall
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]

REQUIRED = [
    "Dockerfile",
    "docker-compose.yml",
    "requirements.txt",
    "app/main.py",
    "app/collectors/manager.py",
    "app/storage/app_db.py",
    "app/storage/metrics_db.py",
    "frontend/package.json",
    "frontend/src/App.vue",
    "config/supervisord.conf",
    "exporters/qnap-exporter/telegraf.conf",
    "exporters/qnap-host-exporter/telegraf.conf",
    "exporters/qnap-realtime-exporter/qnap-realtime-exporter.py",
    "exporters/qnap-process-exporter/qnap-process-exporter.py",
    "exporters/qnap-pcie-exporter/qnap-pcie-collect.sh",
    "exporters/qnap-fan-exporter/qnap-fan-exporter.py",
]

FORBIDDEN_PATHS = [
    "grafana",
    "config/grafana",
    "prometheus",
    "config/prometheus.yml",
    "exporters/qnap-dashboard-builder",
    "qnap-exporter",
]

errors: list[str] = []
for rel in REQUIRED:
    if not (ROOT / rel).exists():
        errors.append(f"missing required path: {rel}")
for rel in FORBIDDEN_PATHS:
    if (ROOT / rel).exists():
        errors.append(f"legacy path still exists: {rel}")

compose_path = ROOT / "docker-compose.yml"
if compose_path.exists():
    compose = yaml.safe_load(compose_path.read_text(encoding="utf-8"))
    service = compose.get("services", {}).get("qnap-monitoring", {})
    ports = service.get("ports", [])
    if ports != ["3300:3000"]:
        errors.append(f"only 3300:3000 may be exposed; found {ports!r}")
    env = service.get("environment", {})
    forbidden_env = [key for key in env if key.startswith("GF_") or key.startswith("GRAFANA_") or "PROMETHEUS" in key]
    if forbidden_env:
        errors.append(f"legacy environment variables found: {forbidden_env}")

for rel in ["Dockerfile", "config/supervisord.conf", "docker-compose.yml"]:
    path = ROOT / rel
    if path.exists():
        text = path.read_text(encoding="utf-8").lower()
        if "grafana" in text or "prometheus" in text:
            errors.append(f"legacy runtime reference found in {rel}")

if not compileall.compile_dir(ROOT / "app", quiet=1):
    errors.append("Python compile check failed under app/")

if errors:
    print("Validation failed:")
    for error in errors:
        print(f" - {error}")
    raise SystemExit(1)

print("QNAP Monitoring V9 validation passed")
