#!/bin/sh
set -eu

INTERVAL="${QNAP_SHARE_SCAN_INTERVAL:-3600}"
DISK_INTERVAL="${QNAP_DISK_SCAN_INTERVAL:-86400}"
DISK_RETRY="${QNAP_DISK_STARTUP_RETRY_SECONDS:-60}"
SHARE_RETRY="${QNAP_SHARE_STARTUP_RETRY_SECONDS:-30}"
case "${INTERVAL}" in ''|*[!0-9]*) INTERVAL=3600 ;; esac
case "${DISK_INTERVAL}" in ''|*[!0-9]*) DISK_INTERVAL=86400 ;; esac
case "${DISK_RETRY}" in ''|*[!0-9]*) DISK_RETRY=60 ;; esac
case "${SHARE_RETRY}" in ''|*[!0-9]*) SHARE_RETRY=30 ;; esac

. /usr/local/bin/qnap-detect-platform.sh
qnap_detect_platform
echo "QNAP platform=${QNAP_DETECTED_PLATFORM} filesystem=${QNAP_DETECTED_FS} volume=${QNAP_DETECTED_VOLUME_NAME:-not-detected} arcstats=${QNAP_ARCSTATS:-none}" >&2

# A recreated container can inherit lock directories from the persistent
# cache volume even though the processes that created them no longer exist.
# At this point no refresh worker has been started in this container, so
# both startup locks are safe to remove before launching the workers.
rm -rf \
  /var/cache/qnap-monitoring/disk-refresh.lock \
  /var/cache/qnap-monitoring/refresh.lock \
  2>/dev/null || true

(
  # Identify disks immediately after container startup. If SNMP is not ready,
  # retry every 60 seconds without deleting the last valid cache. After the
  # first successful run, refresh disk health once every 24 hours.
  until /bin/sh /usr/local/bin/qnap-refresh-disks.sh; do
    sleep "${DISK_RETRY}"
  done
  while :; do
    sleep "${DISK_INTERVAL}"
    /bin/sh /usr/local/bin/qnap-refresh-disks.sh || true
  done
) &

(
  # Run the first scan immediately. Empty/invalid results never overwrite a
  # prior valid cache and are retried every 30 seconds until data appears.
  until /bin/sh /usr/local/bin/qnap-refresh-shared-folders.sh; do
    sleep "${SHARE_RETRY}"
  done
  while :; do
    sleep "${INTERVAL}"
    /bin/sh /usr/local/bin/qnap-refresh-shared-folders.sh || true
  done
) &

# The host metrics on port 9274 are served by qnap-metrics-exporter (in the shared
# Python exporter process) from /etc/telegraf/telegraf.conf; this script only keeps
# the two refresh loops running.
wait
