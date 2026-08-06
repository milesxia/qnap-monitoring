#!/usr/bin/env python3
import json
import sys
import urllib.request


def fetch_json(url, timeout=4):
    with urllib.request.urlopen(url, timeout=timeout) as response:
        if response.status >= 400:
            raise RuntimeError(f"HTTP {response.status}")
        return json.loads(response.read().decode("utf-8"))


def check_url(url, timeout=4):
    with urllib.request.urlopen(url, timeout=timeout) as response:
        if response.status >= 400:
            raise RuntimeError(f"HTTP {response.status}")


try:
    state = fetch_json("http://127.0.0.1:3000/api/health")
    if not state.get("ok"):
        raise RuntimeError("Lite control reported not ready")

    mode = state.get("mode", "lite")
    if mode == "full":
        urls = (
            "http://127.0.0.1:3001/api/health",
            "http://127.0.0.1:9090/-/ready",
            "http://127.0.0.1:9273/metrics",
            "http://127.0.0.1:9274/metrics",
            "http://127.0.0.1:9275/metrics",
            "http://127.0.0.1:9276/metrics",
            "http://127.0.0.1:9277/health",
            "http://127.0.0.1:9278/health",
        )
        for url in urls:
            check_url(url)
except Exception as exc:
    print(f"healthcheck failed: {exc}", file=sys.stderr)
    raise SystemExit(1)

print("ok")
