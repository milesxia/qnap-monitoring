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
    "frontend/src/main.js",
    "frontend/src/router.js",
    "frontend/src/shell/AppShell.vue",
    "frontend/src/design/tokens.css",
    "config/supervisord.conf",
    "exporters/qnap-exporter/telegraf.conf",
    "exporters/qnap-host-exporter/telegraf.conf",
    "exporters/qnap-host-exporter/qnap-host-entrypoint.sh",
    "exporters/qnap-host-exporter/qnap-disk-once.conf",
    "exporters/qnap-host-exporter/qnap-refresh-shared-folders.sh",
    "exporters/qnap-realtime-exporter/qnap-realtime-exporter.py",
    "exporters/qnap-process-exporter/qnap-process-exporter.py",
    "exporters/qnap-pcie-exporter/qnap-pcie-collect.sh",
    "exporters/qnap-fan-exporter/qnap-fan-exporter.py",
    # V11
    "README.zh-CN.md",
    "DOCKERHUB.md",
    "LICENSE",
    "CHANGELOG.md",
    "pytest.ini",
    "frontend/public/manifest.webmanifest",
    "frontend/public/sw.js",
    "frontend/src/i18n/source.json",
    "frontend/src/i18n/en.json",
    "scripts/i18n_extract.py",
    "scripts/package/apply.sh",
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
    required_mounts = {"/share:/share:ro", "/proc:/host-proc:ro", "/sys:/host-sys:ro", "/etc/config:/host-etc-config:ro"}
    mounts = set(service.get("volumes", []))
    missing_mounts = sorted(required_mounts - mounts)
    if missing_mounts:
        errors.append(f"generic QNAP host mounts missing: {missing_mounts}")
    # V11: container management on by default, no fixed first password.
    if "/var/run/docker.sock:/var/run/docker.sock" not in mounts:
        errors.append("V11 compose must mount the Docker socket for container management")
    if env.get("QNAP_DOCKER_ENABLED") != "true":
        errors.append("V11 compose must set QNAP_DOCKER_ENABLED to \"true\"")
    if env.get("QNAP_ADMIN_PASSWORD"):
        errors.append("V11 compose must not ship a fixed administrator password")

# V11: one release version everywhere.
import json as _json
import re as _re
config_text = (ROOT / "app/config.py").read_text(encoding="utf-8")
match = _re.search(r'QNAP_MONITORING_VERSION", "([^"]+)"', config_text)
version = match.group(1) if match else ""
package_version = _json.loads((ROOT / "frontend/package.json").read_text(encoding="utf-8")).get("version")
image = (compose_path.exists() and yaml.safe_load(compose_path.read_text(encoding="utf-8"))["services"]["qnap-monitoring"].get("image")) or ""
for where, value in (("frontend/package.json", package_version), ("docker-compose.yml image", image.rsplit(":", 1)[-1])):
    if value != version:
        errors.append(f"version mismatch: app/config.py has {version!r}, {where} has {value!r}")
if f"ARG APP_VERSION={version}" not in (ROOT / "Dockerfile").read_text(encoding="utf-8"):
    errors.append(f"Dockerfile APP_VERSION does not match {version!r}")

for rel in ["Dockerfile", "config/supervisord.conf", "docker-compose.yml"]:
    path = ROOT / rel
    if path.exists():
        # The prometheus_client output (Telegraf's format, served by the metrics
        # exporter) is how collectors publish; only the removed Grafana /
        # Prometheus servers are legacy.
        text = path.read_text(encoding="utf-8").lower().replace("prometheus_client", "")
        if "grafana" in text or "prometheus" in text:
            errors.append(f"legacy runtime reference found in {rel}")

# Regression guard: V8.17 host acquisition scripts use these exact Telegraf
# paths. Changing the COPY destination silently removes memory, volume/share,
# and disk-inventory metrics on real QNAP NAS devices.
dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8") if (ROOT / "Dockerfile").exists() else ""
for required in (
    "COPY exporters/qnap-host-exporter/telegraf.conf /etc/telegraf/telegraf.conf",
    "COPY exporters/qnap-host-exporter/qnap-disk-once.conf /etc/telegraf/qnap-disk-once.conf",
):
    if required not in dockerfile:
        errors.append(f"V8.17 host-exporter config path regression: missing `{required}`")

metrics_exporter = ROOT / "exporters/qnap-metrics-exporter/qnap-metrics-exporter.py"
if metrics_exporter.exists() and "/etc/telegraf/telegraf.conf" not in metrics_exporter.read_text(encoding="utf-8"):
    errors.append("qnap-metrics-exporter.py no longer reads the V8.17 host-exporter config path")
refresh_disks = ROOT / "exporters/qnap-host-exporter/qnap-refresh-disks.sh"
if refresh_disks.exists() and "/etc/telegraf/qnap-disk-once.conf" not in refresh_disks.read_text(encoding="utf-8"):
    errors.append("qnap-refresh-disks.sh no longer reads the V8.17 disk inventory config path")

manager_path = ROOT / "app/collectors/manager.py"
if manager_path.exists():
    manager_text = manager_path.read_text(encoding="utf-8")
    for metric in (
        "qnap_host_memory_used_percent",
        "qnap_shared_folder_summary_total_bytes",
        "qnap_shared_folder_summary_used_percent",
        "qnap_shared_folder_usage_size_bytes",
        "qnap_disk_inventory_capacity_bytes",
    ):
        if metric not in manager_text:
            errors.append(f"V8.17 dashboard metric mapping missing from V9 collector manager: {metric}")

history_path = ROOT / "app/api/history.py"
if history_path.exists():
    history_text = history_path.read_text(encoding="utf-8")
    if "qnap_shared_folder_summary_used_percent" not in history_text:
        errors.append("V9 history storage metric must retain V8.17 shared-folder summary semantics")

realtime_path = ROOT / "exporters/qnap-realtime-exporter/qnap-realtime-exporter.py"
if realtime_path.exists():
    realtime_text = realtime_path.read_text(encoding="utf-8")
    if 'user_agent.startswith("Prometheus/")' in realtime_text:
        errors.append("Alpha.3 regression: realtime exporter still depends on Prometheus User-Agent and will freeze CPU/network in V9")
    if "Every /metrics scrape is a" not in realtime_text:
        errors.append("Alpha.3 realtime exporter refresh fix is not applied; run scripts/apply-alpha3-realtime-fix.py")

dashboard_api = ROOT / "app/api/dashboard.py"
if dashboard_api.exists() and '@router.post("/refresh")' not in dashboard_api.read_text(encoding="utf-8"):
    errors.append("Alpha.3 manual core refresh API is missing")

# One interface: the page of earlier versions and its styles must not come back.
for rel in ("App.vue", "Root.vue", "style.css", "dashboardTemplates.js", "admin/AdminShell.vue"):
    if (ROOT / "frontend/src" / rel).exists():
        errors.append(f"replaced in 11.0.0-alpha.10, must be removed: frontend/src/{rel}")

if not compileall.compile_dir(ROOT / "app", quiet=1):
    errors.append("Python compile check failed under app/")

if errors:
    print("Validation failed:")
    for error in errors:
        print(f" - {error}")
    raise SystemExit(1)

print(f"QNAP Monitoring V11 validation passed ({version})")
