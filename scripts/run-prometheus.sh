#!/bin/sh
set -eu
exec /usr/local/bin/prometheus \
  --config.file=/etc/qnap-monitoring/prometheus.yml \
  --storage.tsdb.path=/data/prometheus \
  --storage.tsdb.retention.time="${PROMETHEUS_RETENTION:-30d}" \
  --web.enable-lifecycle \
  --web.listen-address=0.0.0.0:9090
