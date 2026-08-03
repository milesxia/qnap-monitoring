ARG PYTHON_VERSION=3.12-alpine
FROM python:${PYTHON_VERSION}
COPY qnap-realtime-exporter.py /usr/local/bin/qnap-realtime-exporter.py
RUN chmod +x /usr/local/bin/qnap-realtime-exporter.py
ENTRYPOINT ["python3", "/usr/local/bin/qnap-realtime-exporter.py"]
