ARG TELEGRAF_VERSION=1.39.2
FROM telegraf:${TELEGRAF_VERSION}
USER root
COPY telegraf.conf /etc/telegraf/telegraf.conf
COPY qnap-pcie-collect.sh /usr/local/bin/qnap-pcie-collect.sh
RUN chmod +x /usr/local/bin/qnap-pcie-collect.sh
CMD ["telegraf", "--config", "/etc/telegraf/telegraf.conf"]
