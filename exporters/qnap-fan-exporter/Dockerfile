FROM python:3.12-alpine
COPY qnap-fan-exporter.py /usr/local/bin/qnap-fan-exporter.py
RUN chmod +x /usr/local/bin/qnap-fan-exporter.py
CMD ["python3", "/usr/local/bin/qnap-fan-exporter.py"]
