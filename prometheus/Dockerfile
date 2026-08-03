FROM prom/prometheus:latest
COPY prometheus.yml /etc/prometheus/prometheus.yml
CMD [ \
    "--config.file=/etc/prometheus/prometheus.yml", \
    "--storage.tsdb.path=/prometheus", \
    "--storage.tsdb.retention.time=30d", \
    "--web.enable-lifecycle" \
]
