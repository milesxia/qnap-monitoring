#!/bin/sh
set -eu

. /usr/local/bin/qnap-detect-platform.sh
qnap_detect_platform
TARGET="${QNAP_DETECTED_DATA_ROOT}"

if [ -z "${TARGET}" ] || [ ! -d "${TARGET}" ]; then
  echo "Cannot auto-detect QNAP data volume" >&2
  exit 1
fi

STATFS="$(stat -f -c '%S %b %a' "${TARGET}" 2>/dev/null || true)"
set -- ${STATFS}
if [ "$#" -ne 3 ]; then
  echo "Cannot read data-volume capacity: ${TARGET}" >&2
  exit 1
fi

BLOCK_SIZE="$1"
TOTAL_BLOCKS="$2"
AVAILABLE_BLOCKS="$3"

TOTAL_BYTES="$(awk -v block="${BLOCK_SIZE}" -v count="${TOTAL_BLOCKS}" 'BEGIN { printf "%.0f", block*count }')"
AVAILABLE_BYTES="$(awk -v block="${BLOCK_SIZE}" -v count="${AVAILABLE_BLOCKS}" 'BEGIN { printf "%.0f", block*count }')"
USED_BYTES="$(awk -v total="${TOTAL_BYTES}" -v available="${AVAILABLE_BYTES}" 'BEGIN { used=total-available; if (used<0) used=0; printf "%.0f", used }')"
USED_PERCENT="$(awk -v total="${TOTAL_BYTES}" -v used="${USED_BYTES}" 'BEGIN { if (total>0) printf "%.6f", used*100/total; else print "0" }')"

VOLUME_TAG="$(qnap_escape_tag "${QNAP_DETECTED_VOLUME_NAME}")"
FS_TAG="$(qnap_escape_tag "${QNAP_DETECTED_FS}")"
printf 'qnap_host_disk,volume=%s,filesystem=%s total=%s,available=%s,used=%s,used_percent=%s\n' \
  "${VOLUME_TAG}" "${FS_TAG}" "${TOTAL_BYTES}" "${AVAILABLE_BYTES}" "${USED_BYTES}" "${USED_PERCENT}"
