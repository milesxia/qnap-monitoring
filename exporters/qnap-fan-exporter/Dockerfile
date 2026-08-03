ARG PYTHON_VERSION=3.12-alpine
FROM python:${PYTHON_VERSION}
RUN apk add --no-cache coreutils
COPY qnap-fan-exporter.py /usr/local/bin/qnap-fan-exporter.py
RUN chmod +x /usr/local/bin/qnap-fan-exporter.py
ENTRYPOINT ["python3", "/usr/local/bin/qnap-fan-exporter.py"]
