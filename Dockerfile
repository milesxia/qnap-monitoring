ARG TELEGRAF_VERSION=1.39.2-alpine
ARG PROMETHEUS_VERSION=v3.13.2
ARG GRAFANA_VERSION=latest

FROM telegraf:${TELEGRAF_VERSION} AS telegraf
FROM prom/prometheus:${PROMETHEUS_VERSION} AS prometheus
FROM grafana/grafana:${GRAFANA_VERSION}

USER root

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
      python3 \
      sed \
      supervisor \
      tzdata \
      util-linux

COPY --from=telegraf /usr/bin/telegraf /usr/local/bin/telegraf
COPY --from=prometheus /bin/prometheus /usr/local/bin/prometheus
COPY --from=prometheus /bin/promtool /usr/local/bin/promtool

COPY exporters/qnap-exporter/telegraf.conf /etc/qnap-monitoring/qnap-exporter.conf
COPY exporters/qnap-host-exporter/telegraf.conf /etc/telegraf/telegraf.conf
COPY exporters/qnap-host-exporter/qnap-disk-once.conf /etc/telegraf/qnap-disk-once.conf
COPY exporters/qnap-host-exporter/*.sh /usr/local/bin/
COPY exporters/qnap-realtime-exporter/qnap-realtime-exporter.py /usr/local/bin/
COPY exporters/qnap-process-exporter/qnap-process-exporter.py /usr/local/bin/
COPY exporters/qnap-pcie-exporter/telegraf.conf /etc/qnap-monitoring/qnap-pcie-exporter.conf
COPY exporters/qnap-pcie-exporter/qnap-pcie-collect.sh /usr/local/bin/
COPY exporters/qnap-fan-exporter/qnap-fan-exporter.py /usr/local/bin/
COPY exporters/qnap-dashboard-builder/qnap-dashboard-builder.py /usr/local/bin/
COPY exporters/qnap-dashboard-builder/qnap-cn-base.json /templates/qnap-cn-base.json

COPY services/qnap-lite-control/qnap-lite-control.py /usr/local/bin/qnap-lite-control.py
COPY services/qnap-lite-control/qnap_runtime.py /usr/local/bin/qnap_runtime.py
COPY services/qnap-lite-control/index.html /opt/qnap-lite/index.html
COPY services/qnap-lite-control/login.html /opt/qnap-lite/login.html

COPY config/prometheus.yml /etc/qnap-monitoring/prometheus.yml
COPY config/grafana/provisioning/ /etc/grafana/provisioning/
COPY config/supervisord.conf /etc/supervisord.conf
COPY scripts/run-prometheus.sh /usr/local/bin/run-prometheus.sh
COPY scripts/healthcheck.py /usr/local/bin/healthcheck.py
COPY scripts/container-entrypoint.sh /usr/local/bin/container-entrypoint.sh

RUN chmod +x /usr/local/bin/*.sh /usr/local/bin/*.py \
    && mkdir -p /data/grafana /data/prometheus /data/dashboards /data/state /data/cache/host /data/cache/pcie /templates /opt/qnap-lite \
    && chown -R 472:0 /etc/grafana/provisioning /data/grafana /data/dashboards

ENV TZ=Asia/Shanghai \
    QNAP_MONITORING_VERSION=8.18.2-test \
    NAS_IP=192.168.2.210 \
    SNMP_COMMUNITY=public \
    QNAP_HOSTNAME=QNAP-NAS \
    QNAP_CONTROL_PORT=3000 \
    QNAP_AUTH_FILE=/data/state/auth.json \
    QNAP_SETTINGS_FILE=/data/state/settings.json \
    QNAP_SESSION_SECRET_FILE=/data/state/session-secret \
    QNAP_SESSION_COOKIE=qnap_monitor_session \
    QNAP_SESSION_TTL_SECONDS=604800 \
    QNAP_EXTERNAL_PORT=3300 \
    QNAP_GRAFANA_HOST=127.0.0.1 \
    QNAP_GRAFANA_PORT=3001 \
    QNAP_LITE_HTML=/opt/qnap-lite/index.html \
    QNAP_LITE_LOGIN_HTML=/opt/qnap-lite/login.html \
    QNAP_LITE_PROCESS_TOP_N=8 \
    QNAP_SUPERVISOR_CONFIG=/etc/supervisord.conf \
    QNAP_REALTIME_EXPORTER_PORT=9277 \
    QNAP_REALTIME_EXPORTER_VERSION=8.18.2-test \
    QNAP_REALTIME_PROC_ROOT=/host-proc \
    QNAP_HOST_ROOT=/host-proc/1/root \
    QNAP_REALTIME_SYS_ROOT=/host-sys \
    QNAP_REALTIME_CONFIG_ROOT=/host-etc-config \
    QNAP_PROCESS_PROC_ROOT=/host-proc \
    QNAP_PROCESS_PASSWD=/host-etc-config/passwd \
    QNAP_PROCESS_EXPORTER_PORT=9276 \
    QNAP_HOST_SYS_ROOT=/host-sys \
    QNAP_HOST_PROC_ROOT=/host-proc \
    QNAP_HOST_CONFIG_ROOT=/host-etc-config \
    QNAP_PCIE_CACHE_ROOT=/data/cache/pcie \
    QNAP_FAN_EXPORTER_PORT=9278 \
    QNAP_FAN_SYS_ROOT=/host-sys \
    QNAP_FAN_HOST_ROOT=/host-proc/1/root \
    QNAP_FAN_HAL_REFRESH_SECONDS=600 \
    QNAP_SNMP_METRICS_URL=http://127.0.0.1:9273/metrics \
    QNAP_PCIE_METRICS_URL=http://127.0.0.1:9275/metrics \
    QNAP_DASHBOARD_TEMPLATE=/templates/qnap-cn-base.json \
    QNAP_DASHBOARD_OUTPUT=/data/dashboards/qnap-cn.json \
    QNAP_DASHBOARD_STATE=/data/state/dashboard-build-state.json \
    QNAP_DASHBOARD_BUILDER_VERSION=8.18.2-test \
    QNAP_DASHBOARD_SCHEMA_VERSION=8.18.2-test \
    GF_SERVER_HTTP_ADDR=0.0.0.0 \
    GF_SERVER_HTTP_PORT=3001 \
    GF_SERVER_SERVE_FROM_SUB_PATH=true \
    GF_SECURITY_ALLOW_EMBEDDING=true \
    GF_AUTH_PROXY_ENABLED=true \
    GF_AUTH_PROXY_HEADER_NAME=X-WEBAUTH-USER \
    GF_AUTH_PROXY_HEADER_PROPERTY=username \
    GF_AUTH_PROXY_AUTO_SIGN_UP=true \
    GF_AUTH_PROXY_WHITELIST=127.0.0.1 \
    GF_AUTH_PROXY_ENABLE_LOGIN_TOKEN=true \
    GF_AUTH_DISABLE_LOGIN_FORM=true \
    GF_AUTH_DISABLE_SIGNOUT_MENU=true \
    GF_USERS_AUTO_ASSIGN_ORG_ROLE=Admin \
    GF_PATHS_DATA=/data/grafana \
    GF_PATHS_PROVISIONING=/etc/grafana/provisioning \
    GF_DATABASE_TYPE=sqlite3 \
    GF_USERS_ALLOW_SIGN_UP=false \
    GF_USERS_DEFAULT_LANGUAGE=zh-Hans \
    GF_DASHBOARDS_DEFAULT_HOME_DASHBOARD_PATH=/data/dashboards/qnap-cn.json \
    GF_DASHBOARDS_MIN_REFRESH_INTERVAL=10s

EXPOSE 3000 9090 9273 9274 9275 9276 9277 9278
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=10s --start-period=30s --retries=5 \
  CMD ["python3", "/usr/local/bin/healthcheck.py"]

ENTRYPOINT ["/usr/local/bin/container-entrypoint.sh"]
