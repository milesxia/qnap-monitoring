# syntax=docker/dockerfile:1
ARG TELEGRAF_VERSION=1.39.2-alpine
ARG TELEGRAF_SOURCE_VERSION=1.39.2
ARG GO_VERSION=1.26-alpine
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

FROM telegraf:${TELEGRAF_VERSION} AS telegraf

# A Telegraf with only the plugins the collectors use. The official build carries
# hundreds of plugins and is the largest part of the image. Cross-compiled on the
# build machine (no emulation). If anything goes wrong here, the image falls back
# to the official binary below, so the build never fails because of this stage.
FROM --platform=$BUILDPLATFORM golang:${GO_VERSION} AS telegraf-build
ARG TELEGRAF_SOURCE_VERSION
ARG TARGETOS
ARG TARGETARCH
ENV TELEGRAF_TAGS=custom,inputs.snmp,inputs.exec,outputs.prometheus_client,outputs.file,parsers.influx,serializers.influx
RUN apk add --no-cache git \
    && mkdir -p /out \
    && if git clone --quiet --depth 1 --branch "v${TELEGRAF_SOURCE_VERSION}" https://github.com/influxdata/telegraf.git /src \
         && cd /src \
         && CGO_ENABLED=0 GOOS="${TARGETOS}" GOARCH="${TARGETARCH}" go build -trimpath -tags "${TELEGRAF_TAGS}" \
              -ldflags "-s -w -X github.com/influxdata/telegraf/internal.Version=${TELEGRAF_SOURCE_VERSION}" \
              -o /out/telegraf ./cmd/telegraf; \
       then echo "custom Telegraf built" > /out/build.log; \
       else rm -f /out/telegraf; echo "custom Telegraf build failed; using the official binary" > /out/build.log; fi

# Docker Compose (standalone binary) for Compose project actions.
FROM docker/compose-bin:${COMPOSE_VERSION} AS compose

FROM python:${PYTHON_VERSION}
ARG APP_VERSION=11.0.0-alpha.4
LABEL org.opencontainers.image.title="QNAP Monitoring" \
      org.opencontainers.image.description="Self-hosted QNAP NAS dashboard, service desktop and Docker management" \
      org.opencontainers.image.version="${APP_VERSION}" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.vendor="milesxia (community project, not affiliated with QNAP)"

RUN apk add --no-cache \
      bash \
      coreutils \
      curl \
      findutils \
      gawk \
      grep \
      net-snmp-tools \
      pciutils \
      procps \
      sed \
      tzdata \
      util-linux

COPY --from=compose /docker-compose /usr/local/bin/docker-compose

WORKDIR /app
COPY requirements.txt /app/requirements.txt
# supervisor from pip: Alpine's package would pull in a second Python.
RUN pip install --no-cache-dir -r /app/requirements.txt supervisor==4.3.0

COPY app /app/app
COPY --from=frontend-build /src/dist /app/frontend

COPY exporters/qnap-exporter/telegraf.conf /etc/qnap-monitoring/qnap-exporter.conf
# qnap-host-exporter keeps the exact V8.17 config locations because its
# entrypoint and disk refresh scripts intentionally reference /etc/telegraf.
COPY exporters/qnap-host-exporter/telegraf.conf /etc/telegraf/telegraf.conf
COPY exporters/qnap-host-exporter/qnap-disk-once.conf /etc/telegraf/qnap-disk-once.conf
COPY exporters/qnap-host-exporter/*.sh /usr/local/bin/
COPY exporters/qnap-realtime-exporter/qnap-realtime-exporter.py /usr/local/bin/
COPY exporters/qnap-process-exporter/qnap-process-exporter.py /usr/local/bin/
COPY exporters/qnap-pcie-exporter/telegraf.conf /etc/qnap-monitoring/qnap-pcie-exporter.conf
COPY exporters/qnap-pcie-exporter/qnap-pcie-collect.sh /usr/local/bin/
COPY exporters/qnap-fan-exporter/qnap-fan-exporter.py /usr/local/bin/
COPY exporters/qnap-python-exporters.py /usr/local/bin/

# Use the slim Telegraf only if it loads every collector configuration.
RUN --mount=type=bind,from=telegraf,source=/usr/bin,target=/opt/telegraf-official \
    --mount=type=bind,from=telegraf-build,source=/out,target=/opt/telegraf-custom \
    variant=official; \
    if [ -x /opt/telegraf-custom/telegraf ]; then \
      variant=custom; \
      for conf in /etc/qnap-monitoring/qnap-exporter.conf /etc/telegraf/telegraf.conf /etc/telegraf/qnap-disk-once.conf /etc/qnap-monitoring/qnap-pcie-exporter.conf; do \
        NAS_IP=127.0.0.1 SNMP_COMMUNITY=public QNAP_HOSTNAME=check \
          /opt/telegraf-custom/telegraf config check --strict-env-handling --config "$conf" >/dev/null 2>&1 || variant=official; \
      done; \
    fi; \
    if [ "$variant" = custom ]; then cp /opt/telegraf-custom/telegraf /usr/local/bin/telegraf; \
    else cp /opt/telegraf-official/telegraf /usr/local/bin/telegraf; fi; \
    echo "$variant" > /etc/qnap-monitoring/telegraf-variant; \
    /usr/local/bin/telegraf --version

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
  CMD curl -fsS http://127.0.0.1:3000/api/health || exit 1

ENTRYPOINT ["/usr/local/bin/container-entrypoint.sh"]
