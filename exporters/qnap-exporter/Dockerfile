ARG TELEGRAF_VERSION=1.32.2-alpine
FROM telegraf:${TELEGRAF_VERSION}
COPY telegraf.conf /etc/telegraf/telegraf.conf
CMD ["telegraf", "--config", "/etc/telegraf/telegraf.conf"]
