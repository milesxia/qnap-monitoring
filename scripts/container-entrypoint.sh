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

# Grafana's official image uses UID 472 and GID 0.
chown -R 472:0 /data/grafana /data/dashboards 2>/dev/null || true
chmod -R u+rwX,g+rwX /data/grafana /data/dashboards 2>/dev/null || true

exec /usr/bin/supervisord -c /etc/supervisord.conf
