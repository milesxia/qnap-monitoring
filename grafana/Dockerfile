ARG GRAFANA_VERSION=latest
FROM grafana/grafana:${GRAFANA_VERSION}
USER root
COPY provisioning/ /etc/grafana/provisioning/
RUN chown -R grafana:grafana /etc/grafana/provisioning
USER grafana
