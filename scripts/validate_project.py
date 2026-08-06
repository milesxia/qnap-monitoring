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
    "services/qnap-lite-control/qnap-lite-control.py",
    "services/qnap-lite-control/index.html",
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
service = services["qnap-monitoring"]
if "env_file" in service:
    print("The unified deployment must not depend on env_file", file=sys.stderr)
    raise SystemExit(1)
if service.get("image") != "milesxia/qnap-monitoring:8.18.1-test":
    print("docker-compose.yml must use the 8.18.1-test image", file=sys.stderr)
    raise SystemExit(1)
ports = {str(item) for item in service.get("ports", [])}
if "3300:3000" not in ports:
    print("docker-compose.yml is missing the unified 3300:3000 UI mapping", file=sys.stderr)
    raise SystemExit(1)
if any(item.endswith(":3001") or item == "3001" for item in ports):
    print("Grafana port 3001 must remain internal; do not expose a second UI port", file=sys.stderr)
    raise SystemExit(1)

environment = service.get("environment", {})
expected_placeholders = {
    "NAS_IP": "192.168.50.1",
    "SNMP_COMMUNITY": "SNMP里设置的社区名称",
    "QNAP_HOSTNAME": "QNAP-NAS",
    "GF_SECURITY_ADMIN_USER": "qnap",
    "GF_SECURITY_ADMIN_PASSWORD": "qnap1234",
}
for key, value in expected_placeholders.items():
    if environment.get(key) != value:
        print(f"docker-compose.yml changed required placeholder {key}", file=sys.stderr)
        raise SystemExit(1)

for legacy_key in ("QNAP_CONTROL_USER", "QNAP_CONTROL_PASSWORD"):
    if legacy_key in environment:
        print(f"docker-compose.yml must not define legacy {legacy_key}", file=sys.stderr)
        raise SystemExit(1)

auth_proxy_expected = {
    "GF_AUTH_PROXY_ENABLED": "true",
    "GF_AUTH_PROXY_HEADER_NAME": "X-WEBAUTH-USER",
    "GF_AUTH_PROXY_WHITELIST": "127.0.0.1",
    "GF_AUTH_DISABLE_LOGIN_FORM": "true",
}
for key, value in auth_proxy_expected.items():
    if str(environment.get(key)).lower() != value.lower():
        print(f"docker-compose.yml missing unified auth setting {key}", file=sys.stderr)
        raise SystemExit(1)

if environment.get("QNAP_AUTH_FILE") != "/data/state/auth.json":
    print("docker-compose.yml must persist the unified auth file", file=sys.stderr)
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

supervisor_text = (ROOT / "config/supervisord.conf").read_text(encoding="utf-8")
if "[program:qnap-lite-control]" not in supervisor_text or "autostart=true" not in supervisor_text:
    print("Supervisor must autostart qnap-lite-control", file=sys.stderr)
    raise SystemExit(1)
for program in (
    "qnap-exporter",
    "qnap-host-exporter",
    "qnap-realtime-exporter",
    "qnap-process-exporter",
    "qnap-pcie-exporter",
    "qnap-fan-exporter",
    "qnap-dashboard-builder",
    "prometheus",
    "grafana",
):
    block = supervisor_text.split(f"[program:{program}]", 1)
    if len(block) != 2 or "autostart=false" not in block[1].split("[program:", 1)[0]:
        print(f"Full service {program} must default to autostart=false", file=sys.stderr)
        raise SystemExit(1)

controller_text = (ROOT / "services/qnap-lite-control/qnap-lite-control.py").read_text(encoding="utf-8")
index_text = (ROOT / "services/qnap-lite-control/index.html").read_text(encoding="utf-8")
for marker in ("class AuthStore", "PBKDF2", "/api/account", "X-WEBAUTH-USER"):
    if marker.lower() not in controller_text.lower():
        print(f"controller missing account marker: {marker}", file=sys.stderr)
        raise SystemExit(1)
for marker in ("账户设置", "accountModal", "saveAccount", "Full 完整模式", "qnap8528", "fanNote"):
    if marker not in index_text:
        print(f"Lite UI missing marker: {marker}", file=sys.stderr)
        raise SystemExit(1)

for marker in ("scan_hwmon_fans", "qnap8528_hwmon", "fan_diagnostics"):
    if marker not in controller_text:
        print(f"controller missing qnap8528 marker: {marker}", file=sys.stderr)
        raise SystemExit(1)

fan_exporter_text = (ROOT / "exporters/qnap-fan-exporter/qnap-fan-exporter.py").read_text(encoding="utf-8")
for marker in ("scan_qnap8528_hwmon", "qnap8528_hwmon", "qnap_fan_qnap8528_hwmon_info"):
    if marker not in fan_exporter_text:
        print(f"fan exporter missing qnap8528 marker: {marker}", file=sys.stderr)
        raise SystemExit(1)

print("Unified Lite/Full UI, account and qnap8528 fan validation passed")
