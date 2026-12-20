# syntax=docker/dockerfile:1
ARG COMPOSE_VERSION=v5.8.1
ARG NODE_VERSION=22-alpine
ARG PYTHON_VERSION=3.13-alpine

FROM --platform=$BUILDPLATFORM node:${NODE_VERSION} AS frontend-build
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
COPY frontend/vite.config.js ./vite.config.js
COPY frontend/index.html ./index.html
COPY frontend/public ./public
COPY frontend/src ./src
RUN npm ci --no-audit --no-fund \
    && npm run build

# Docker Compose (standalone binary) for Compose project actions.
FROM docker/compose-bin:${COMPOSE_VERSION} AS compose

FROM python:${PYTHON_VERSION}
ARG APP_VERSION=11.0.0-alpha.7
LABEL org.opencontainers.image.title="QNAP Monitoring" \
      org.opencontainers.image.description="Self-hosted QNAP NAS dashboard, service desktop and Docker management" \
      org.opencontainers.image.version="${APP_VERSION}" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.vendor="milesxia (community project, not affiliated with QNAP)"

# Only what the collection scripts and the panel call (tests/test_v11_alpha6_image_tools.py
# keeps this list and the commands in sync). GNU coreutils, findutils, gawk, grep
# and sed stay because the V8.17 host scripts were validated with them;
# net-snmp-tools is for the SNMP integration.
RUN apk add --no-cache \
      coreutils \
      findutils \
      gawk \
      grep \
      net-snmp-tools \
      sed \
      tzdata

COPY --from=compose /docker-compose /usr/local/bin/docker-compose

WORKDIR /app
COPY requirements.txt /app/requirements.txt
# supervisor from pip: Alpine's package would pull in a second Python.
# pip itself is not needed at run time, so it leaves with the build; so do
# ensurepip (creates virtual environments) and pydoc_data (interactive help()).
RUN pip install --no-cache-dir -r /app/requirements.txt supervisor==4.3.0 \
    && pip uninstall -y pip \
    && rm -rf /root/.cache /usr/local/lib/python3.*/ensurepip /usr/local/lib/python3.*/pydoc_data

COPY app /app/app
COPY --from=frontend-build /src/dist /app/frontend

# The exporters still use Telegraf's configuration format and the V8.17 file
# locations; qnap-metrics-exporter.py runs them (Telegraf itself is not in the image).
COPY exporters/qnap-exporter/telegraf.conf /etc/qnap-monitoring/qnap-exporter.conf
COPY exporters/qnap-host-exporter/telegraf.conf /etc/telegraf/telegraf.conf
COPY exporters/qnap-host-exporter/qnap-disk-once.conf /etc/telegraf/qnap-disk-once.conf
COPY exporters/qnap-host-exporter/*.sh /usr/local/bin/
COPY exporters/qnap-realtime-exporter/qnap-realtime-exporter.py /usr/local/bin/
COPY exporters/qnap-process-exporter/qnap-process-exporter.py /usr/local/bin/
COPY exporters/qnap-pcie-exporter/telegraf.conf /etc/qnap-monitoring/qnap-pcie-exporter.conf
COPY exporters/qnap-pcie-exporter/qnap-pcie-collect.sh /usr/local/bin/
COPY exporters/qnap-fan-exporter/qnap-fan-exporter.py /usr/local/bin/
COPY exporters/qnap-metrics-exporter/qnap-metrics-exporter.py /usr/local/bin/
COPY exporters/qnap-python-exporters.py /usr/local/bin/

COPY config/supervisord.conf /etc/supervisord.conf
COPY scripts/container-entrypoint.sh /usr/local/bin/container-entrypoint.sh

RUN chmod +x /usr/local/bin/*.sh /usr/local/bin/*.py \
    && mkdir -p /data/cache/host /data/cache/pcie /data/state /var/log/supervisor

ENV PYTHONPATH=/app \
    TZ=Asia/Shanghai \
    QNAP_MONITORING_VERSION=${APP_VERSION} \
    QNAP_DATA_DIR=/data \
    QNAP_FRONTEND_DIR=/app/frontend \
    QNAP_WEB_PORT=3000 \
    QNAP_DEFAULT_MODE=lite \
    NAS_IP=192.168.1.100 \
    SNMP_COMMUNITY=public \
    QNAP_HOSTNAME=QNAP-NAS \
    QNAP_REALTIME_EXPORTER_VERSION=${APP_VERSION} \
    QNAP_REALTIME_EXPORTER_PORT=9277 \
    QNAP_REALTIME_SAMPLE_SECONDS=1 \
    QNAP_REALTIME_PROC_ROOT=/host-proc \
    QNAP_REALTIME_SYS_ROOT=/host-sys \
    QNAP_REALTIME_CONFIG_ROOT=/host-etc-config \
    QNAP_PROCESS_PROC_ROOT=/host-proc \
    QNAP_PROCESS_EXPORTER_PORT=9276 \
    QNAP_HOST_SYS_ROOT=/host-sys \
    QNAP_HOST_PROC_ROOT=/host-proc \
    QNAP_HOST_CONFIG_ROOT=/host-etc-config \
    QNAP_PCIE_HOST_ROOT=/host-proc/1/root \
    QNAP_PCIE_CACHE_ROOT=/data/cache/pcie \
    QNAP_FAN_EXPORTER_PORT=9278 \
    QNAP_FAN_SYS_ROOT=/host-sys \
    QNAP_FAN_HOST_ROOT=/host-proc/1/root \
    QNAP_FAN_HAL_REFRESH_SECONDS=600 \
    QNAP_SNMP_METRICS_URL=http://127.0.0.1:9273/metrics \
    QNAP_PCIE_METRICS_URL=http://127.0.0.1:9275/metrics

EXPOSE 3000
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=10s --start-period=45s --retries=5 \
  CMD python3 -I -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:3000/api/health', timeout=8)" || exit 1

ENTRYPOINT ["/usr/local/bin/container-entrypoint.sh"]
