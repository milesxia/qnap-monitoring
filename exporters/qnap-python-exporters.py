#!/usr/bin/env python3
"""Runs every exporter in one Python process.

The realtime, process and fan exporters, and the SNMP, host and PCIe exporters
that used to be three Telegraf processes (qnap-metrics-exporter). Each still
listens on its own port and keeps its own module state; sharing one
interpreter saves the memory of the others. If any of them stops, the whole
process exits so supervisord restarts them together.
"""
import importlib.util
import os
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXPORTERS = ("qnap-realtime-exporter", "qnap-process-exporter", "qnap-fan-exporter", "qnap-metrics-exporter")


def load(name):
    path = HERE / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run(name, module):
    try:
        module.main()
    except BaseException as exc:  # a server that stops is a failure either way
        print(f"{name} stopped: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
    finally:
        os._exit(1)


def main():
    for name in EXPORTERS:
        threading.Thread(target=run, args=(name, load(name)), name=name, daemon=True).start()
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
