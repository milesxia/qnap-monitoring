from __future__ import annotations

from collections import Counter
import hashlib
import json
import re
from typing import Any

from app.storage.navigation_identity_db import NavigationIdentityError, NavigationIdentityStore


def inventory_is_complete(response: Any, requested_limit: int = 200) -> bool:
    """Absence is meaningful only in a complete, well-formed Docker inventory.

    Older Docker clients requested exactly `limit` items, so reaching that limit
    cannot prove completeness. New clients probe one additional item and set the
    explicit flag. Invalid or duplicate IDs also make absence unsafe to infer.
    """
    if not isinstance(response, dict) or not isinstance(response.get("items"), list):
        return False
    if response.get("truncated") or response.get("inventory_complete") is False:
        return False
    items = response["items"]
    try:
        limit = max(1, min(int(response.get("limit", requested_limit)), int(requested_limit), 200))
    except (TypeError, ValueError):
        return False
    if len(items) > limit or (len(items) == limit and response.get("inventory_complete") is not True):
        return False
    ids = [str(item.get("id", item.get("container_id", ""))).strip().lower() if isinstance(item, dict) else "" for item in items]
    return all(re.fullmatch(r"[a-f0-9]{64}", value) for value in ids) and len(ids) == len(set(ids))


def _clean_name(value: Any) -> str:
    text = str(value or "").strip().lstrip("/").casefold()
    text = re.sub(r"\s+", "-", text)
    return text[:160]


def _image_repository(value: Any) -> str:
    text = str(value or "").strip().casefold()
    if not text:
        return ""
    if re.fullmatch(r"(?:sha256:)?[a-f0-9]{64}", text):
        # A bare image digest cannot identify a repository across an update.
        return ""
    if "@" in text:
        text = text.split("@", 1)[0]
    last = text.rsplit("/", 1)[-1]
    if ":" in last:
        text = text[: -(len(last) - last.rfind(":"))]
    return text.rstrip(":")[:256]


def _digest(values: list[str]) -> str:
    values = sorted({str(value) for value in values if str(value)})
    if not values:
        return ""
    return hashlib.sha256(json.dumps(values, separators=(",", ":")).encode("utf-8")).hexdigest()[:32]


def fingerprint_from_item(item: Any) -> dict[str, str]:
    """Build a privacy-minimized replacement fingerprint from Docker metadata.

    No environment values, command arguments, labels, secrets or raw mount paths are stored.
    """
    if not isinstance(item, dict):
        return {}
    metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
    cached = metadata.get("identity_fingerprint")
    if isinstance(cached, dict):
        allowed = {"name", "image_repo", "ports_sig", "mounts_sig", "networks_sig", "compose_sig"}
        return {key: str(cached.get(key, ""))[:256] for key in allowed}

    names = item.get("names") if isinstance(item.get("names"), list) else []
    name = item.get("name", item.get("container_name"))
    if not name:
        name = next((value for value in names if isinstance(value, str) and value.strip()), "")
    name = _clean_name(name)
    image = item.get("image", item.get("Image", ""))
    image_repo = _image_repository(image)

    ports = item.get("ports", item.get("Ports"))
    if ports is None:
        ports = metadata.get("ports", [])
    port_values: list[str] = []
    if isinstance(ports, list):
        for port in ports[:64]:
            if not isinstance(port, dict):
                continue
            private = port.get("PrivatePort", port.get("private_port", ""))
            public = port.get("PublicPort", port.get("public_port", ""))
            protocol = str(port.get("Type", port.get("type", "tcp"))).casefold()
            port_values.append(f"{private}/{public}/{protocol}")
    ports_sig = _digest(port_values)

    mounts = item.get("mounts", item.get("Mounts", []))
    mount_values: list[str] = []
    if isinstance(mounts, list):
        for mount in mounts[:64]:
            if not isinstance(mount, dict):
                continue
            # Hash path tuples so the database does not expose host filesystem paths.
            source = str(mount.get("Source", mount.get("source", ""))).rstrip("/")
            target = str(mount.get("Destination", mount.get("destination", ""))).rstrip("/")
            kind = str(mount.get("Type", mount.get("type", ""))).casefold()
            rw = str(mount.get("RW", mount.get("rw", ""))).casefold()
            if source or target:
                mount_values.append(hashlib.sha256(f"{kind}|{source}|{target}|{rw}".encode("utf-8")).hexdigest()[:24])
    mounts_sig = _digest(mount_values)

    networks = item.get("networks", item.get("Networks"))
    network_values: list[str] = []
    if isinstance(networks, dict):
        network_values = [str(value).casefold() for value in networks.keys()]
    elif isinstance(networks, list):
        network_values = [str(value.get("name", value.get("Name", ""))).casefold() if isinstance(value, dict) else str(value).casefold() for value in networks[:64]]
    else:
        settings = item.get("NetworkSettings")
        if isinstance(settings, dict) and isinstance(settings.get("Networks"), dict):
            network_values = [str(value).casefold() for value in settings["Networks"].keys()]
    networks_sig = _digest(network_values)
    if item.get("identity_metadata_truncated"):
        # A digest of only a prefix could equate different mount/network sets.
        ports_sig = mounts_sig = networks_sig = ""

    labels = item.get("labels", item.get("Labels", {}))
    labels = labels if isinstance(labels, dict) else {}
    project = str(labels.get("com.docker.compose.project", "")).strip().casefold()
    service = str(labels.get("com.docker.compose.service", "")).strip().casefold()
    number = str(labels.get("com.docker.compose.container-number", "")).strip()
    compose_sig = _digest([f"{project}|{service}|{number}"]) if project and service else ""
    return {
        "name": name,
        "image_repo": image_repo,
        "ports_sig": ports_sig,
        "mounts_sig": mounts_sig,
        "networks_sig": networks_sig,
        "compose_sig": compose_sig,
    }


def identity_from_labels(labels: Any) -> dict[str, str] | None:
    """Use explicit app identity or Docker Compose's built-in labels when available."""
    if not isinstance(labels, dict):
        return None
    app_id = labels.get("qnap.monitoring.app-id", labels.get("com.qnap-monitoring.app-id"))
    if isinstance(app_id, str) and app_id.strip():
        value = app_id.strip().casefold()
        if len(value) <= 120 and re.fullmatch(r"[a-z0-9][a-z0-9_.:/-]{0,119}", value):
            return {"identity_key": "app:" + value, "identity_source": "app_label"}
    project = labels.get("com.docker.compose.project")
    service = labels.get("com.docker.compose.service")
    number = labels.get("com.docker.compose.container-number")
    if all(isinstance(value, str) and value.strip() for value in (project, service, number)):
        project_value = project.strip().casefold()
        service_value = service.strip().casefold()
        number_value = number.strip()
        working_dir = labels.get("com.docker.compose.project.working_dir")
        if isinstance(working_dir, str) and working_dir.strip():
            normalized_dir = working_dir.strip().replace("\\", "/").rstrip("/").casefold()
            project_scope = "path-" + hashlib.sha256(normalized_dir.encode("utf-8")).hexdigest()[:24]
        else:
            project_scope = project_value
        if len(project_value) <= 120 and len(service_value) <= 128 and len(number_value) <= 10 and number_value.isdigit():
            return {
                "identity_key": f"compose:{project_scope}:{service_value}:{number_value}",
                "identity_source": "compose",
                "project_name": project_value,
                "service_name": service_value,
            }
    return None


def identity_from_item(item: Any) -> dict[str, str] | None:
    if not isinstance(item, dict):
        return None
    metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
    key = metadata.get("stable_identity_key")
    source = metadata.get("stable_identity_source")
    if isinstance(key, str) and key.strip() and source in {"app_label", "compose", "container_metadata"}:
        return {
            "identity_key": key.strip(),
            "identity_source": source,
            "project_name": str(metadata.get("compose_project") or "") or None,
            "service_name": str(metadata.get("compose_service") or "") or None,
        }
    labels = item.get("labels", item.get("Labels", {}))
    explicit = identity_from_labels(labels)
    if explicit:
        return explicit
    fingerprint = fingerprint_from_item(item)
    name = fingerprint.get("name", "")
    if not name:
        return None
    digest = hashlib.sha256(name.encode("utf-8")).hexdigest()[:40]
    return {"identity_key": "container-name:" + digest, "identity_source": "container_metadata"}


def fingerprint_match(old: dict[str, Any], new: dict[str, Any]) -> tuple[int, str]:
    """Conservative score. A name alone is never enough to auto-rebind."""
    if not isinstance(old, dict) or not isinstance(new, dict):
        return 0, "insufficient_metadata"
    # Compose/app identity is handled using the complete, scoped stable key.
    # compose_sig alone omits the project directory and must not bypass it.
    same_name = bool(old.get("name") and old.get("name") == new.get("name"))
    same_image = bool(old.get("image_repo") and old.get("image_repo") == new.get("image_repo"))
    same_mounts = bool(old.get("mounts_sig") and old.get("mounts_sig") == new.get("mounts_sig"))
    same_ports = bool(old.get("ports_sig") and old.get("ports_sig") == new.get("ports_sig"))
    same_networks = bool(old.get("networks_sig") and old.get("networks_sig") == new.get("networks_sig"))
    score = (6 if same_name else 0) + (4 if same_image else 0) + (5 if same_mounts else 0) + (3 if same_ports else 0) + (1 if same_networks else 0)
    conflicting_mounts = bool(old.get("mounts_sig") and new.get("mounts_sig") and not same_mounts)
    if same_name and ((same_image and not conflicting_mounts) or (same_mounts and same_ports)):
        return score, "name_and_runtime_fingerprint"
    if not same_name and same_image and same_mounts and same_ports:
        return score, "renamed_runtime_fingerprint"
    return 0, "insufficient_match"


class NavigationIdentityService:
    """Reconcile Docker runtime IDs to durable navigation cards without YAML edits."""

    def __init__(self, store: NavigationIdentityStore, engine: Any = None):
        self.store = store
        self.engine = engine

    def bind_card(self, card_id: str, identity_key: str, identity_source: str, **metadata: Any) -> dict[str, Any]:
        return self.store.bind_card(card_id, identity_key, identity_source, **metadata)

    def _identified_items(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        identified: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            container_id = str(item.get("id", item.get("container_id", ""))).strip().lower()
            if not container_id:
                continue
            identity = identity_from_item(item)
            if not identity:
                continue
            fingerprint = fingerprint_from_item(item)
            if identity.get("identity_source") == "container_metadata" and not fingerprint.get("name"):
                continue
            names = item.get("names") if isinstance(item.get("names"), list) else []
            container_name = item.get("name", item.get("container_name"))
            if not container_name:
                container_name = next((name for name in names if isinstance(name, str)), "")
            identified.append({
                "node_id": "local", "container_id": container_id,
                **identity, "fingerprint": fingerprint,
                "container_name": _clean_name(container_name) or None,
            })
        return identified

    def reconcile_items(
        self,
        items: list[dict[str, Any]],
        *,
        inventory_complete: bool,
        previous_candidates: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        if not inventory_complete:
            return {"status": "skipped", "reason": "inventory_incomplete", "bound": 0, "rebound": 0, "ambiguous": 0, "conflicts": 0}
        # Keep live IDs even when a container has no usable name/identity.
        # Otherwise a metadata-poor *live* old container could look absent.
        raw_ids = [str(item.get("id", item.get("container_id", ""))).strip().lower() if isinstance(item, dict) else "" for item in items]
        if any(not re.fullmatch(r"[a-f0-9]{64}", value) for value in raw_ids) or len(raw_ids) != len(set(raw_ids)):
            return {"status": "skipped", "reason": "inventory_invalid", "bound": 0, "rebound": 0, "ambiguous": 0, "conflicts": 0}
        identified = self._identified_items(items)
        key_counts = Counter(item["identity_key"] for item in identified)
        id_counts = Counter(item["container_id"] for item in identified)
        ambiguous_keys = {key for key, count in key_counts.items() if count != 1}
        ambiguous_ids = {container_id for container_id, count in id_counts.items() if count != 1}
        live_ids = set(raw_ids)
        bound = rebound = ambiguous = conflicts = 0
        attached_cards: set[str] = set()

        # Bind/update fingerprints for containers already attached to a navigation card.
        for item in identified:
            if item["identity_key"] in ambiguous_keys or item["container_id"] in ambiguous_ids:
                ambiguous += 1
                continue
            existing_card = self._find_card_for_container(item["container_id"])
            if not existing_card:
                continue
            attached_cards.add(existing_card["card_id"])
            current_mapping = self.store.get_by_card(existing_card["card_id"])
            try:
                if current_mapping:
                    self.store.update_fingerprint(existing_card["card_id"], item["fingerprint"], container_name=item.get("container_name"))
                else:
                    self.store.bind_card(
                        existing_card["card_id"], item["identity_key"], item["identity_source"],
                        expected_container_id=item["container_id"], project_name=item.get("project_name"),
                        service_name=item.get("service_name"), container_name=item.get("container_name"),
                        fingerprint=item["fingerprint"],
                    )
                    bound += 1
            except NavigationIdentityError:
                conflicts += 1

        # First use stable app IDs and Docker Compose's built-in labels.
        for item in identified:
            # A generated container-name key is only an index. It is not proof
            # that a later container with the same name is the same application.
            if item["identity_source"] not in {"app_label", "compose"}:
                continue
            key = item["identity_key"]
            if key in ambiguous_keys or item["container_id"] in ambiguous_ids:
                continue
            mapping = self.store.get_by_identity("local", key)
            if not mapping or mapping["current_container_id"] == item["container_id"]:
                continue
            if mapping["current_container_id"] in live_ids:
                ambiguous += 1
                continue
            try:
                result = self.store.rebind_container(
                    mapping["card_id"], mapping["current_container_id"], item["container_id"],
                    identity_key=key, identity_source=item["identity_source"],
                    reason="automatic_stable_identity_reconciliation",
                    project_name=item.get("project_name"), service_name=item.get("service_name"),
                    container_name=item.get("container_name"), fingerprint=item["fingerprint"],
                )
                if result.get("status") == "rebound":
                    rebound += 1
                    attached_cards.add(mapping["card_id"])
            except NavigationIdentityError:
                conflicts += 1

        # Metadata matching covers standalone containers that have no custom labels.
        # Previous accepted discovery records provide the pre-update snapshot; no YAML changes are needed.
        old_records_by_card: dict[str, dict[str, Any]] = {}
        for item in (previous_candidates or []):
            if not isinstance(item, dict) or item.get("lifecycle_state") != "accepted" or item.get("presence_state") != "missing" or not item.get("card_id"):
                continue
            if str(item.get("container_id", "")).lower() in live_ids:
                continue
            old_records_by_card[str(item["card_id"])] = dict(item)

        # Existing app-owned bindings also retain a fingerprint, including cards that
        # were created manually and never passed through the discovery Accept button.
        for mapping in self.store.list_bindings(limit=500):
            card_id = str(mapping.get("card_id", ""))
            old_container_id = str(mapping.get("current_container_id", "")).lower()
            fingerprint = mapping.get("fingerprint") if isinstance(mapping.get("fingerprint"), dict) else {}
            if not card_id or not fingerprint or not old_container_id or old_container_id in live_ids:
                continue
            synthetic = {
                "candidate_id": "identity:" + str(mapping.get("identity_id", card_id)),
                "card_id": card_id,
                "container_id": old_container_id,
                "name": mapping.get("container_name") or fingerprint.get("name", ""),
                "image": fingerprint.get("image_repo", ""),
                "metadata": {"identity_fingerprint": fingerprint},
                "lifecycle_state": "accepted",
                "presence_state": "missing",
            }
            previous = old_records_by_card.get(card_id)
            if previous is None:
                old_records_by_card[card_id] = synthetic
            else:
                previous_meta = previous.get("metadata") if isinstance(previous.get("metadata"), dict) else {}
                if not isinstance(previous_meta.get("identity_fingerprint"), dict):
                    previous["metadata"] = {**previous_meta, "identity_fingerprint": fingerprint}
                previous["container_id"] = old_container_id

        old_records = list(old_records_by_card.values())
        new_records = [item for item in identified if item["container_id"] not in ambiguous_ids and item["identity_key"] not in ambiguous_keys]
        pair_scores: dict[tuple[str, str], tuple[int, str]] = {}
        for old in old_records:
            old_meta = old.get("metadata") if isinstance(old.get("metadata"), dict) else {}
            mapping = self.store.get_by_card(str(old["card_id"]))
            old_container_id = str(mapping["current_container_id"] if mapping else old.get("container_id", "")).lower()
            if old_container_id in live_ids:
                continue
            old_fp = mapping.get("fingerprint") if mapping and isinstance(mapping.get("fingerprint"), dict) and mapping.get("fingerprint") else None
            if not old_fp:
                old_fp = old_meta.get("identity_fingerprint") if isinstance(old_meta.get("identity_fingerprint"), dict) else None
            if not old_fp:
                old_fp = fingerprint_from_item({"name": old.get("name"), "image": old.get("image"), "metadata": old_meta})
            for new in new_records:
                if new["container_id"] == str(old.get("container_id", "")).lower():
                    continue
                if new.get("container_id") in live_ids and self._container_already_bound(new["container_id"]):
                    continue
                old_source = mapping.get("identity_source") if mapping else old_meta.get("stable_identity_source")
                old_key = mapping.get("identity_key") if mapping else old_meta.get("stable_identity_key")
                if old_source in {"app_label", "compose"}:
                    # Explicit identities must not fall back to a weaker match
                    # against another Compose project or application label.
                    if old_key != new.get("identity_key"):
                        continue
                score, reason = fingerprint_match(old_fp, new["fingerprint"])
                if score:
                    pair_scores[(str(old["candidate_id"]), new["container_id"])] = (score, reason)

        old_best: dict[str, tuple[str, int, str, bool]] = {}
        for old in old_records:
            key = str(old["candidate_id"])
            choices = [(new_id, score, reason) for (old_id, new_id), (score, reason) in pair_scores.items() if old_id == key]
            choices.sort(key=lambda value: value[1], reverse=True)
            if choices:
                tied = len(choices) > 1 and choices[0][1] == choices[1][1]
                old_best[key] = (choices[0][0], choices[0][1], choices[0][2], tied)
        new_best: dict[str, tuple[str, int, bool]] = {}
        for new in new_records:
            choices = [(old_id, score) for (old_id, new_id), (score, _) in pair_scores.items() if new_id == new["container_id"]]
            choices.sort(key=lambda value: value[1], reverse=True)
            if choices:
                tied = len(choices) > 1 and choices[0][1] == choices[1][1]
                new_best[new["container_id"]] = (choices[0][0], choices[0][1], tied)

        by_candidate = {str(item["candidate_id"]): item for item in old_records}
        by_container = {item["container_id"]: item for item in new_records}
        for old_candidate_id, (new_id, score, reason, old_tied) in old_best.items():
            reverse = new_best.get(new_id)
            if old_tied or reverse is None or reverse[0] != old_candidate_id or reverse[2]:
                ambiguous += 1
                continue
            old = by_candidate[old_candidate_id]
            new = by_container[new_id]
            card_id = str(old["card_id"])
            if card_id in attached_cards:
                continue
            mapping = self.store.get_by_card(card_id)
            old_id = str(old["container_id"]).lower()
            if mapping:
                old_id = mapping["current_container_id"]
                if old_id in live_ids:
                    ambiguous += 1
                    continue
                stable_key = mapping["identity_key"]
                stable_source = mapping["identity_source"]
            else:
                stable_key = new["identity_key"]
                stable_source = new["identity_source"]
            try:
                result = self.store.rebind_container(
                    card_id, old_id, new_id,
                    identity_key=stable_key, identity_source=stable_source,
                    reason="automatic_metadata_fingerprint_reconciliation",
                    project_name=new.get("project_name"), service_name=new.get("service_name"),
                    container_name=new.get("container_name"), fingerprint=new["fingerprint"],
                )
                if result.get("status") == "rebound":
                    rebound += 1
                    attached_cards.add(card_id)
            except NavigationIdentityError:
                conflicts += 1

        return {
            "status": "complete", "bound": bound, "rebound": rebound,
            "ambiguous": ambiguous, "conflicts": conflicts,
            "identified_containers": len(identified),
            "metadata_candidates": len(old_records),
        }

    def _container_already_bound(self, container_id: str) -> bool:
        import sqlite3
        with self.store._lock, self.store._connection() as conn:
            row = conn.execute(
                "SELECT 1 FROM navigation_cards WHERE node_id='local' AND card_type='container' AND container_id=? LIMIT 1",
                (container_id,),
            ).fetchone()
        return row is not None

    def _find_card_for_container(self, container_id: str) -> dict[str, Any] | None:
        with self.store._lock, self.store._connection() as conn:
            row = conn.execute(
                "SELECT card_id,node_id,container_id,card_type FROM navigation_cards WHERE node_id='local' AND card_type='container' AND container_id=?",
                (container_id,),
            ).fetchone()
        return dict(row) if row else None

    def reconcile_engine_inventory(self) -> dict[str, Any]:
        if self.engine is None:
            return {"status": "unavailable", "reason": "docker_engine_unavailable", "bound": 0, "rebound": 0}
        try:
            response = self.engine.list_containers(200)
        except Exception as exc:
            code = getattr(exc, "code", "docker_engine_unavailable")
            return {"status": "unavailable", "reason": str(code)[:80], "bound": 0, "rebound": 0}
        if not isinstance(response, dict) or not isinstance(response.get("items"), list):
            return {"status": "unavailable", "reason": "invalid_engine_response", "bound": 0, "rebound": 0}
        if response.get("truncated"):
            return {"status": "skipped", "reason": "inventory_truncated", "bound": 0, "rebound": 0}
        if not inventory_is_complete(response, 200):
            return {"status": "skipped", "reason": "inventory_incomplete", "bound": 0, "rebound": 0}
        return self.reconcile_items(response["items"], inventory_complete=True)

    def rebind_confirmed(
        self,
        card_id: str,
        expected_old_container_id: str,
        new_container_id: str,
        *,
        confirm: bool,
    ) -> dict[str, Any]:
        if confirm is not True:
            raise NavigationIdentityError("confirmation_required", "Container rebinding requires confirm=true", 400)
        if self.engine is None:
            raise NavigationIdentityError("docker_engine_unavailable", "Docker Engine inventory is unavailable", 503)
        try:
            response = self.engine.list_containers(200)
        except Exception as exc:
            code = getattr(exc, "code", "docker_engine_unavailable")
            raise NavigationIdentityError(str(code)[:80], "Docker Engine inventory is unavailable", 503) from exc
        if not inventory_is_complete(response, 200):
            raise NavigationIdentityError("container_inventory_unavailable", "A complete Docker inventory is required to confirm the replacement container", 503)
        requested_id = str(new_container_id).strip().lower()
        matches = [
            item for item in response["items"]
            if isinstance(item, dict) and str(item.get("id", "")).lower().startswith(requested_id)
        ]
        if len(matches) != 1:
            code = "replacement_container_ambiguous" if len(matches) > 1 else "replacement_container_not_found"
            message = "The replacement container ID matches more than one live container" if len(matches) > 1 else "The replacement container is not present in the current Docker inventory"
            raise NavigationIdentityError(code, message, 409 if len(matches) > 1 else 404)
        target = matches[0]
        resolved_new_id = str(target.get("id", "")).lower()
        identity = identity_from_item(target) or {"identity_key": "container-manual:" + resolved_new_id[:24], "identity_source": "container_metadata"}
        existing = self.store.get_by_card(card_id)
        # The card's app-owned identity remains durable even after an explicitly
        # confirmed rename. Passing the newly inferred key would reject that
        # valid confirmation as an identity-key conflict in the store.
        if existing:
            identity = {**identity, "identity_key": existing["identity_key"], "identity_source": existing["identity_source"]}
        return self.store.rebind_container(
            card_id, expected_old_container_id, resolved_new_id,
            identity_key=identity.get("identity_key"), identity_source=identity.get("identity_source", "container_metadata"),
            reason="administrator_confirmed_rebind",
            project_name=identity.get("project_name"), service_name=identity.get("service_name"),
            container_name=fingerprint_from_item(target).get("name"), fingerprint=fingerprint_from_item(target),
        )
