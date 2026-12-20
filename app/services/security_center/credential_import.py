"""Create the services a Docker-Panel backup used, with their accounts and keys.

Runs after a navigation import is committed, only when the administrator ticked
"also import accounts and keys". Credentials go straight into the encrypted
integration store and the encrypted Lucky setting; they are never written to
the import plan, receipt or audit log.
"""
from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit


def _same_service(existing: dict[str, Any], provider_id: str, base_url: str) -> bool:
    if existing.get("provider_id") != provider_id:
        return False
    a, b = urlsplit(str(existing.get("base_url") or "")), urlsplit(base_url)
    return (a.scheme, a.hostname, a.port) == (b.scheme, b.hostname, b.port)


def import_credentials(collected: dict[str, list[dict]], integration_manager: Any, address_store: Any) -> dict[str, Any]:
    result: dict[str, Any] = {"integrations_created": [], "integrations_reused": [], "integrations_failed": [],
                              "lucky": None, "mapping": {}}
    existing = integration_manager.list_instances() if integration_manager is not None else []
    for entry in collected.get("integrations", []):
        name = str(entry.get("name") or entry.get("provider_id") or "")[:100]
        if integration_manager is None:
            result["integrations_failed"].append({"name": name, "code": "integrations_unavailable"})
            continue
        match = next((item for item in existing if _same_service(item, entry["provider_id"], entry["base_url"])), None)
        if match is not None:
            result["integrations_reused"].append({"name": match.get("name") or name, "instance_id": match["instance_id"]})
            result["mapping"][entry["source_id"]] = match["instance_id"]
            continue
        try:
            created = integration_manager.create_instance({
                "provider_id": entry["provider_id"], "name": name, "base_url": entry["base_url"],
                "credentials": entry.get("credentials") or {}, "enabled": bool(entry.get("enabled", True)),
            })
        except Exception as exc:  # report and carry on with the others
            result["integrations_failed"].append({"name": name, "code": getattr(exc, "code", type(exc).__name__)})
            continue
        existing.append(created)
        result["integrations_created"].append({"name": name, "instance_id": created["instance_id"]})
        result["mapping"][entry["source_id"]] = created["instance_id"]

    lucky = next(iter(collected.get("lucky", [])), None)
    if lucky is not None:
        if address_store is None:
            result["lucky"] = {"status": "failed", "code": "address_policy_unavailable"}
        else:
            try:
                current = address_store.get_policy("local")
            except Exception:
                current = {}
            if current.get("lucky_token_configured"):
                result["lucky"] = {"status": "kept", "reason": "already_configured"}
            else:
                try:
                    address_store.update_policy("local", {"lucky_enabled": bool(lucky.get("enabled", True)),
                                                          "lucky_base_url": lucky["base_url"], "lucky_token": lucky["token"]})
                    result["lucky"] = {"status": "configured"}
                except Exception as exc:
                    result["lucky"] = {"status": "failed", "code": getattr(exc, "code", type(exc).__name__)}
    return result
