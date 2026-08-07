#!/usr/bin/env python3
from __future__ import annotations

import argparse
from pathlib import Path

root = Path(__file__).resolve().parents[1]
path = root / "exporters/qnap-realtime-exporter/qnap-realtime-exporter.py"

OLD = '''        user_agent = self.headers.get("User-Agent", "")
        with state_lock:
            try:
                if user_agent.startswith("Prometheus/"):
                    payload_text = refresh_for_prometheus()
                else:
                    if previous is None:
                        payload_text = refresh_for_prometheus()
                    else:
                        payload_text = cached_payload
'''
NEW = '''        # V9 no longer has a Prometheus server. Every /metrics scrape is a
        # real host snapshot so CPU and network delta metrics continue moving.
        # state_lock serializes automatic and manual refreshes safely.
        with state_lock:
            try:
                payload_text = refresh_for_prometheus()
'''


def build_updated(text: str) -> tuple[str, str]:
    if OLD in text:
        updated = text.replace(OLD, NEW, 1)
        state = "needs_update"
    elif 'user_agent.startswith("Prometheus/")' in text:
        raise SystemExit("Alpha.3 patch found the old Prometheus gate but its structure differs; stop and inspect the file")
    elif "Every /metrics scrape is a" in text:
        updated = text
        state = "already_applied"
    else:
        raise SystemExit("Unexpected realtime exporter version; Alpha.3 patch not applied")

    updated = updated.replace(
        "# HELP qnap_realtime_effective_scrape_interval_seconds Actual interval between Prometheus scrapes.",
        "# HELP qnap_realtime_effective_scrape_interval_seconds Actual interval between realtime metric refreshes.",
    )
    needle = '        self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")\n'
    if needle in updated and 'self.send_header("Cache-Control", "no-store")' not in updated:
        updated = updated.replace(needle, needle + '        self.send_header("Cache-Control", "no-store")\n', 1)
    return updated, state


def main() -> None:
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true", help="preview only (default)")
    group.add_argument("--apply", action="store_true", help="write the fix")
    args = parser.parse_args()
    mode = "--apply" if args.apply else "--check"

    text = path.read_text(encoding="utf-8")
    updated, state = build_updated(text)
    print(f"Target: {path.relative_to(root)}")
    print("Fix: remove obsolete Prometheus User-Agent gate; every internal /metrics scrape refreshes /proc + /sys")
    print("Acquisition sources remain unchanged: /proc/stat, /proc/*/net/dev, /proc/*/net/route, /sys/class/net")
    print(f"State: {state}")

    if mode == "--check":
        if state == "needs_update":
            print("Preview only. Re-run with: python3 scripts/apply-alpha3-realtime-fix.py --apply")
        else:
            print("No write needed.")
        return

    if state == "already_applied" and updated == text:
        print("Realtime exporter Alpha.3 fix already applied")
        return
    path.write_text(updated, encoding="utf-8")
    print("Applied Alpha.3 realtime exporter refresh fix")


if __name__ == "__main__":
    main()
