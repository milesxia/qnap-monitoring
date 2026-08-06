#!/bin/sh
set -eu

mkdir -p \
  /data/grafana \
  /data/prometheus \
  /data/dashboards \
  /data/state \
  /data/cache/host \
  /data/cache/pcie \
  /var/log/supervisor

# A recreated container must always start from Lite mode. Remove stale
# Supervisor runtime files; monitoring history under /data is preserved.
rm -f /tmp/qnap-monitoring-supervisor.sock /tmp/supervisord.pid 2>/dev/null || true

# The host-exporter scripts use this historical path. Keep it as a symlink
# so all persistent state stays under the single /data mount.
rm -rf /var/cache/qnap-monitoring
ln -s /data/cache/host /var/cache/qnap-monitoring

# Grafana listens on an internal backend port. Users always enter through
# the Lite control proxy on the single external port, default 3300.
QNAP_EXTERNAL_PORT="${QNAP_EXTERNAL_PORT:-3300}"
if [ -z "${GF_SERVER_ROOT_URL:-}" ]; then
  GF_SERVER_ROOT_URL="http://${NAS_IP:-127.0.0.1}:${QNAP_EXTERNAL_PORT}/grafana/"
fi
GF_SERVER_SERVE_FROM_SUB_PATH="${GF_SERVER_SERVE_FROM_SUB_PATH:-true}"
GF_SECURITY_ALLOW_EMBEDDING="${GF_SECURITY_ALLOW_EMBEDDING:-true}"
export GF_SERVER_ROOT_URL GF_SERVER_SERVE_FROM_SUB_PATH GF_SECURITY_ALLOW_EMBEDDING

# Grafana's official image uses UID 472 and GID 0.
chown -R 472:0 /data/grafana /data/dashboards 2>/dev/null || true
chmod -R u+rwX,g+rwX /data/grafana /data/dashboards 2>/dev/null || true

exec /usr/bin/supervisord -c /etc/supervisord.conf
