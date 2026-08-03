ARG GRAFANA_VERSION=latest
FROM grafana/grafana:${GRAFANA_VERSION}

USER root
COPY --chown=472:0 provisioning/ /etc/grafana/provisioning/
USER 472
