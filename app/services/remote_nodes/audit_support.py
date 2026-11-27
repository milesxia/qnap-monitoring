from __future__ import annotations

import hashlib
import hmac
import json

from .store import RemoteNodeError


def verify_audit_chain(store) -> dict:
    with store.connection() as db:
        rows = db.execute("SELECT * FROM sc_audit ORDER BY sequence ASC").fetchall()
    previous = "0" * 64
    checked = 0
    for row in rows:
        item = dict(row)
        event = {
            "event_id": item["event_id"], "created_at": int(item["created_at"]),
            "actor": item["actor"], "role": item["role"], "node": item["node"],
            "action": item["action"], "target": item["target"], "request_id": item["request_id"],
            "result": item["result"], "detail_json": item["detail_json"],
            "previous_hash": item["previous_hash"],
        }
        if not hmac.compare_digest(str(item["previous_hash"]), previous):
            return {"valid": False, "checked": checked, "broken_sequence": int(item["sequence"]), "reason": "previous_hash_mismatch"}
        expected = hmac.new(store.vault.audit_key, store_json_bytes(event), "sha256").hexdigest()
        if not hmac.compare_digest(expected, str(item["entry_hash"])):
            return {"valid": False, "checked": checked, "broken_sequence": int(item["sequence"]), "reason": "entry_hash_mismatch"}
        previous = str(item["entry_hash"])
        checked += 1
    return {"valid": True, "checked": checked, "last_sequence": int(rows[-1]["sequence"]) if rows else 0,
            "last_hash": previous, "integrity_model": "local HMAC chain; external anchoring is not configured"}


def store_json_bytes(value) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def export_audit_rows(store, limit: int = 100000):
    limit = max(1, min(int(limit), 100000))
    with store.connection() as db:
        rows = db.execute("SELECT * FROM sc_audit ORDER BY sequence ASC LIMIT ?", (limit,)).fetchall()
    for row in rows:
        item = dict(row)
        try:
            item["detail"] = json.loads(item.pop("detail_json"))
        except json.JSONDecodeError:
            item["detail"] = {"error_code": "audit_detail_invalid"}
            item.pop("detail_json", None)
        yield item
