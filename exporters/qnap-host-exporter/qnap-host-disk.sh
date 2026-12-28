#!/bin/sh
set -eu

. /usr/local/bin/qnap-detect-platform.sh
qnap_detect_platform
TARGET="${QNAP_DETECTED_DATA_ROOT}"

if [ -z "${TARGET}" ] || [ ! -d "${TARGET}" ]; then
  echo "Cannot auto-detect QNAP data volume" >&2
  exit 1
fi

STATFS="$(stat -f -c '%S %b' "${TARGET}" 2>/dev/null || true)"
set -- ${STATFS}
if [ "$#" -ne 2 ]; then
  echo "Cannot read data-volume capacity: ${TARGET}" >&2
  exit 1
fi
TOTAL_BYTES="$(awk -v block="$1" -v count="$2" 'BEGIN { printf "%.0f", block*count }')"
VOLUME_TAG="$(qnap_escape_tag "${QNAP_DETECTED_VOLUME_NAME}")"
FS_TAG="$(qnap_escape_tag "${QNAP_DETECTED_FS}")"
printf 'qnap_host_disk,volume=%s,filesystem=%s total=%s\n' "${VOLUME_TAG}" "${FS_TAG}" "${TOTAL_BYTES}"

# Every data volume with what is really used on it: files, snapshots, apps and system data, as Storage &
# Snapshots counts it. Adding up the shared folders misses all but the files.
volume_label() {
  # QTS keeps the names people gave their volumes in /etc/volume.conf.
  conf="${QNAP_VOLUME_CONF:-${QNAP_PROC_ROOT}/1/root/etc/volume.conf}"
  [ -r "${conf}" ] || return 0
  awk -F= -v wanted="$1" '
    function trim(s) { gsub(/^[ \t]+|[ \t\r]+$/, "", s); return s }
    /^\[/ { if (map == wanted && name != "") { print name; found=1; exit } name=""; map="" }
    trim($1) == "volName" { name=trim($2) }
    trim($1) == "mappingName" { map=trim($2) }
    END { if (!found && map == wanted && name != "") print name }
  ' "${conf}" 2>/dev/null || true
}

SEEN_SOURCES=" "
for root in "${QNAP_SHARE_ROOT}"/CACHEDEV*_DATA "${QNAP_SHARE_ROOT}"/ZFS*_DATA; do
  [ -d "${root}" ] || continue
  DF_ROW="$(df -Pk "${root}" 2>/dev/null | awk 'NR==2 { print $1, $(NF-4), $(NF-3), $(NF-2); exit }' || true)"
  set -- ${DF_ROW}
  [ "$#" -eq 4 ] || continue
  case "$2$3$4" in *[!0-9]*) continue ;; esac
  [ "$2" -gt 0 ] || continue
  case "${SEEN_SOURCES}" in *" $1 "*) continue ;; esac
  SEEN_SOURCES="${SEEN_SOURCES}$1 "
  volume="${root##*/}"
  case "${volume}" in ZFS*) pool="${1%%/*}" ;; *) pool="" ;; esac
  label="$(volume_label "$1")"
  printf 'qnap_host_volume,volume=%s,name=%s,pool=%s,filesystem=%s total=%s,used=%s,free=%s,used_percent=%s\n' \
    "$(qnap_escape_tag "${volume}")" "$(qnap_escape_tag "${label:--}")" "$(qnap_escape_tag "${pool:--}")" \
    "$(qnap_escape_tag "$(stat -f -c '%T' "${root}" 2>/dev/null || printf unknown)")" \
    "$(awk -v v="$2" 'BEGIN { printf "%.0f", v*1024 }')" "$(awk -v v="$3" 'BEGIN { printf "%.0f", v*1024 }')" "$(awk -v v="$4" 'BEGIN { printf "%.0f", v*1024 }')" \
    "$(awk -v u="$3" -v t="$2" 'BEGIN { printf "%.3f", u*100/t }')"
done
