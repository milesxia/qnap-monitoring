ARG TELEGRAF_VERSION=1.39.2-alpine
FROM telegraf:${TELEGRAF_VERSION}
USER root
COPY telegraf.conf /etc/telegraf/telegraf.conf
COPY qnap-disk-once.conf /etc/telegraf/qnap-disk-once.conf
COPY *.sh /usr/local/bin/
RUN chmod +x /usr/local/bin/*.sh
ENTRYPOINT ["/bin/sh", "/usr/local/bin/qnap-host-entrypoint.sh"]
