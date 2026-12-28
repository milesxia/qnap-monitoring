"""Shared test setup: tests never use the real data directory.

The panel's data directory defaults to /data. A test that starts the real app
would write there: it fails where /data cannot be created (GitHub Actions runs
as an ordinary user), and could touch real data where it can. Set before any
test imports the app, because the settings are read at import time.
"""
from __future__ import annotations

import atexit
import os
import shutil
import tempfile

_DATA_DIR = tempfile.mkdtemp(prefix="qnap-monitoring-tests-")
os.environ["QNAP_DATA_DIR"] = _DATA_DIR
atexit.register(shutil.rmtree, _DATA_DIR, ignore_errors=True)
