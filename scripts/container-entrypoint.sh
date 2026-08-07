#!/bin/sh
set -eu

mkdir -p \
  /data/cache/host \
  /data/cache/pcie \
  /data/state \
  /var/log/supervisor

# 旧 host-exporter 仍使用这个历史缓存路径；统一软链到 /data。
rm -rf /var/cache/qnap-monitoring
ln -s /data/cache/host /var/cache/qnap-monitoring

exec /usr/bin/supervisord -c /etc/supervisord.conf
