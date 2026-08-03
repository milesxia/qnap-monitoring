ARG PYTHON_VERSION=3.12-alpine
FROM python:${PYTHON_VERSION}
COPY qnap-process-exporter.py /usr/local/bin/qnap-process-exporter.py
RUN chmod +x /usr/local/bin/qnap-process-exporter.py
ENTRYPOINT ["python3", "/usr/local/bin/qnap-process-exporter.py"]
