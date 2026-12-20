from __future__ import annotations

import hashlib
import hmac
import json

from .store import RemoteNodeError


def verify_audit_chain(store) -> dict:
    with store.connection() as db:
        anchor = store.audit_anchor(db)
        result = _verify_rows(store, db.execute("SELECT * FROM sc_audit ORDER BY sequence ASC"), anchor)
    result["anchor"] = anchor
    return result


def _verify_rows(store, rows, previous: str) -> dict:
    # Rows are streamed from the cursor, not loaded all at once.
    anchored = previous != "0" * 64
    checked = 0
    last_sequence = 0
    first_sequence = None
    pruned_through = None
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
        last_sequence = int(item["sequence"])
        if first_sequence is None:
            first_sequence = last_sequence
        if item["action"] == "audit.pruned":
            try:
                pruned_through = int(json.loads(item["detail_json"]).get("last_sequence"))
            except (ValueError, TypeError, AttributeError):
                pass
        checked += 1
    # Pruning only ever removes a prefix and records the cut inside the chain (HMAC-protected):
    # the oldest kept event must follow straight on from the newest recorded cut.
    if anchored and (pruned_through is None or first_sequence != pruned_through + 1):
        return {"valid": False, "checked": checked, "broken_sequence": first_sequence or 0, "reason": "unrecorded_prune"}
    return {"valid": True, "checked": checked, "last_sequence": last_sequence,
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
