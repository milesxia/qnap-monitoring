FROM python:3.12-alpine
COPY qnap-process-exporter.py /usr/local/bin/qnap-process-exporter.py
RUN chmod +x /usr/local/bin/qnap-process-exporter.py
CMD ["python3", "/usr/local/bin/qnap-process-exporter.py"]
