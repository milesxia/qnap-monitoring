#!/usr/bin/env python3
import sys
import urllib.request

URLS = (
    "http://127.0.0.1:3000/api/health",
    "http://127.0.0.1:9090/-/ready",
    "http://127.0.0.1:9273/metrics",
    "http://127.0.0.1:9274/metrics",
    "http://127.0.0.1:9275/metrics",
    "http://127.0.0.1:9276/metrics",
    "http://127.0.0.1:9277/health",
    "http://127.0.0.1:9278/health",
)

for url in URLS:
    try:
        with urllib.request.urlopen(url, timeout=4) as response:
            if response.status >= 400:
                raise RuntimeError(f"HTTP {response.status}")
    except Exception as exc:
        print(f"healthcheck failed: {url}: {exc}", file=sys.stderr)
        raise SystemExit(1)

print("ok")
