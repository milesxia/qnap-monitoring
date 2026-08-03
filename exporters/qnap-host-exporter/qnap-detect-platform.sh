#!/bin/sh
qnap_escape_tag() {
  printf '%s' "$1" | sed 's/\\/\\\\/g; s/ /\\ /g; s/,/\\,/g; s/=/\\=/g'
}

qnap_detect_platform() {
  QNAP_PROC_ROOT="${QNAP_HOST_PROC_ROOT:-/host-proc}"
  QNAP_SYS_ROOT="${QNAP_HOST_SYS_ROOT:-/host-sys}"
  QNAP_CONFIG_ROOT="${QNAP_HOST_CONFIG_ROOT:-/host-etc-config}"
  QNAP_SHARE_ROOT="${QNAP_HOST_SHARE_ROOT:-/share}"
  QNAP_SMB_CONF="${QNAP_CONFIG_ROOT}/smb.conf"

  QNAP_DETECTED_DATA_ROOT=""
  QNAP_DETECTED_VOLUME_NAME=""
  QNAP_DETECTED_FS="unknown"
  QNAP_DETECTED_PLATFORM="unknown"
  QNAP_ARCSTATS=""

  if [ -n "${QNAP_DATA_VOLUME_NAME:-}" ] && [ -d "${QNAP_SHARE_ROOT}/${QNAP_DATA_VOLUME_NAME}" ]; then
    QNAP_DETECTED_DATA_ROOT="$(readlink -f "${QNAP_SHARE_ROOT}/${QNAP_DATA_VOLUME_NAME}" 2>/dev/null || true)"
  fi

  if [ -z "${QNAP_DETECTED_DATA_ROOT}" ]; then
    for candidate in "${QNAP_SHARE_ROOT}"/ZFS*_DATA "${QNAP_SHARE_ROOT}"/CACHEDEV*_DATA; do
      [ -d "${candidate}" ] || continue
      QNAP_DETECTED_DATA_ROOT="$(readlink -f "${candidate}" 2>/dev/null || true)"
      [ -n "${QNAP_DETECTED_DATA_ROOT}" ] && break
    done
  fi

  if [ -n "${QNAP_DETECTED_DATA_ROOT}" ]; then
    QNAP_DETECTED_VOLUME_NAME="${QNAP_DETECTED_DATA_ROOT##*/}"
    QNAP_DETECTED_FS="$(stat -f -c '%T' "${QNAP_DETECTED_DATA_ROOT}" 2>/dev/null || printf 'unknown')"
  fi

  for candidate in     "${QNAP_PROC_ROOT}/lpl/kstat/zfs/arcstats"     "${QNAP_PROC_ROOT}/spl/kstat/zfs/arcstats"     "${QNAP_PROC_ROOT}"/*/kstat/zfs/arcstats; do
    if [ -r "${candidate}" ]; then
      QNAP_ARCSTATS="${candidate}"
      break
    fi
  done

  case "${QNAP_DETECTED_FS}" in
    zfs*|ZFS*) QNAP_DETECTED_PLATFORM="quts_hero" ;;
    ext2*|ext3*|ext4*) QNAP_DETECTED_PLATFORM="qts" ;;
  esac
  if [ -n "${QNAP_ARCSTATS}" ]; then
    QNAP_DETECTED_PLATFORM="quts_hero"
  elif [ "${QNAP_DETECTED_PLATFORM}" = "unknown" ]; then
    case "${QNAP_DETECTED_VOLUME_NAME}" in
      CACHEDEV*_DATA) QNAP_DETECTED_PLATFORM="qts" ;;
      ZFS*_DATA) QNAP_DETECTED_PLATFORM="quts_hero" ;;
    esac
  fi

  export QNAP_PROC_ROOT QNAP_SYS_ROOT QNAP_CONFIG_ROOT QNAP_SHARE_ROOT QNAP_SMB_CONF
  export QNAP_DETECTED_DATA_ROOT QNAP_DETECTED_VOLUME_NAME QNAP_DETECTED_FS
  export QNAP_DETECTED_PLATFORM QNAP_ARCSTATS
}
