#!/usr/bin/env python3
from pathlib import Path
import json
import sys
import yaml

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = (
    "Dockerfile",
    "docker-compose.yml",
    ".github/workflows/build-and-push.yml",
    "config/prometheus.yml",
    "config/supervisord.conf",
    "config/grafana/provisioning/datasources/prometheus.yml",
    "config/grafana/provisioning/dashboards/qnap.yml",
    "exporters/qnap-dashboard-builder/qnap-cn-base.json",
)

missing = [path for path in REQUIRED if not (ROOT / path).is_file()]
if missing:
    print("Missing required files:", *missing, sep="\n- ", file=sys.stderr)
    raise SystemExit(1)

with (ROOT / "docker-compose.yml").open(encoding="utf-8") as handle:
    compose = yaml.safe_load(handle)
services = compose.get("services", {})
if list(services) != ["qnap-monitoring"]:
    print("docker-compose.yml must define exactly one qnap-monitoring service", file=sys.stderr)
    raise SystemExit(1)
if "env_file" in services["qnap-monitoring"]:
    print("The unified deployment must not depend on env_file", file=sys.stderr)
    raise SystemExit(1)

with (ROOT / "exporters/qnap-dashboard-builder/qnap-cn-base.json").open(encoding="utf-8") as handle:
    json.load(handle)

with (ROOT / "config/prometheus.yml").open(encoding="utf-8") as handle:
    prometheus = yaml.safe_load(handle)
targets = str(prometheus)
for old_hostname in ("qnap-exporter", "qnap-host-exporter", "qnap-pcie-exporter", "prometheus:9090"):
    if old_hostname in targets:
        print(f"Prometheus still contains multi-container hostname: {old_hostname}", file=sys.stderr)
        raise SystemExit(1)

print("Unified single-container project validation passed")
