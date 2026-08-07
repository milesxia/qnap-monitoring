#!/bin/sh
set -eu

MODE="${1:---check}"

OLD_PATHS="
config/grafana
grafana
prometheus
qnap-exporter
exporters/qnap-dashboard-builder
config/prometheus.yml
scripts/run-prometheus.sh
scripts/healthcheck.py
qnap-monitoring-8.18-test-update.zip
"

REQUIRED_PATHS="
exporters/qnap-exporter/telegraf.conf
exporters/qnap-host-exporter/telegraf.conf
exporters/qnap-realtime-exporter/qnap-realtime-exporter.py
exporters/qnap-process-exporter/qnap-process-exporter.py
exporters/qnap-pcie-exporter/qnap-pcie-collect.sh
exporters/qnap-fan-exporter/qnap-fan-exporter.py
"

missing=0
for path in ${REQUIRED_PATHS}; do
  if [ ! -e "${path}" ]; then
    echo "[ERROR] Missing existing exporter file: ${path}"
    missing=1
  fi
done
if [ "${missing}" -ne 0 ]; then
  echo "Run this script from the qnap-monitoring repository root after extracting the V9 overlay."
  exit 1
fi

echo "QNAP Monitoring V9 repository cleanup"
echo "Mode: ${MODE}"
echo
for path in ${OLD_PATHS}; do
  if [ -e "${path}" ]; then
    echo "[REMOVE] ${path}"
  else
    echo "[SKIP]   ${path} (not present)"
  fi
done

echo
echo "Runtime data under /data/grafana and /data/prometheus is NOT touched by this script."

if [ "${MODE}" = "--check" ]; then
  echo "Preview only. Re-run with: ./scripts/apply-v9.sh --apply"
  exit 0
fi

if [ "${MODE}" != "--apply" ]; then
  echo "Usage: $0 --check | --apply" >&2
  exit 2
fi

for path in ${OLD_PATHS}; do
  if [ -e "${path}" ]; then
    rm -rf -- "${path}"
  fi
done

find . -type d -name __pycache__ -prune -exec rm -rf -- {} + 2>/dev/null || true
find . -type f -name '*.pyc' -delete 2>/dev/null || true

chmod +x scripts/container-entrypoint.sh exporters/qnap-host-exporter/qnap-host-disk.sh scripts/apply-v9.sh

echo "V9 cleanup applied. Next: python3 scripts/validate_project.py"
