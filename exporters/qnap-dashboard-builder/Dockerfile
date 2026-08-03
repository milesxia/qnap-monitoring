ARG PYTHON_VERSION=3.12-alpine
FROM python:${PYTHON_VERSION}
COPY qnap-dashboard-builder.py /usr/local/bin/qnap-dashboard-builder.py
COPY qnap-cn-base.json /templates/qnap-cn-base.json
RUN chmod +x /usr/local/bin/qnap-dashboard-builder.py \
    && mkdir -p /runtime /state
ENTRYPOINT ["python3", "/usr/local/bin/qnap-dashboard-builder.py"]
