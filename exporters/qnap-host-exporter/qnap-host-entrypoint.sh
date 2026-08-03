#!/bin/sh
set -eu

INTERVAL="${QNAP_SHARE_SCAN_INTERVAL:-3600}"
case "${INTERVAL}" in ''|*[!0-9]*) INTERVAL=3600 ;; esac

. /usr/local/bin/qnap-detect-platform.sh
qnap_detect_platform
echo "QNAP platform=${QNAP_DETECTED_PLATFORM} filesystem=${QNAP_DETECTED_FS} volume=${QNAP_DETECTED_VOLUME_NAME:-not-detected}" >&2

rm -rf   /var/cache/qnap-monitoring/disk-refresh.lock   /var/cache/qnap-monitoring/refresh.lock   2>/dev/null || true

(
  until /bin/sh /usr/local/bin/qnap-refresh-disks.sh; do
    sleep 60
  done
  while :; do
    sleep 86400
    /bin/sh /usr/local/bin/qnap-refresh-disks.sh || true
  done
) &

(
  until /bin/sh /usr/local/bin/qnap-refresh-shared-folders.sh; do
    sleep 30
  done
  while :; do
    sleep "${INTERVAL}"
    /bin/sh /usr/local/bin/qnap-refresh-shared-folders.sh || true
  done
) &

exec telegraf --config /etc/telegraf/telegraf.conf
