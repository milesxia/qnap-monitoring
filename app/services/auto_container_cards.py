"""Automatic container cards (like Docker-Panel's auto discovery).

Every scan looks at the containers of this NAS and of every remote node and
gives each container that publishes a TCP port a navigation card. Containers of
this NAS are sorted into groups by purpose (影音, 下载, 网络, ...), with the app's
own icon and name; one the catalog does not know goes to its Compose project's
group. Remote nodes keep one group each. Rules the user asked for:

* on by default; only containers with a published port (or a web label);
* the panel's own container is skipped;
* a card the user edited, hid or moved is never changed by a scan (each card
  remembers what the scan gave it, so a later re-sort leaves changed parts alone);
* a card the user deleted never comes back (its container is remembered);
* a card whose container disappears is marked "removed", not deleted, and is
  unmarked when the container returns;
* an existing card with the same address (for example one imported from
  Docker-Panel) is linked to the container instead of getting a duplicate;
* protected containers' cards are visible to administrators only (enforced
  where cards are listed).

Local containers go through the existing discovery candidates, so container
re-creation keeps the same card through the identity bindings. Remote nodes are
tracked by container name in ``auto_container_cards``.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import os
import re
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from app.services import app_catalog
from app.storage.navigation_db import NavigationError

LOG = logging.getLogger("qnap.docker.autocards")
SETTING_KEY = "auto_container_cards"
DEFAULTS = {"enabled": True, "scan_interval_seconds": 300, "group_mode": "purpose", "group_name": "容器", "remote_nodes": True}
GROUP_MODES = ("purpose", "project", "single")
GROUPS_KEY = "auto_container_groups"
PROJECT_ORDER = 150
WEB_PORTS = (80, 443, 8080, 8443, 3000, 5000, 8000, 8096, 8920, 9000, 32400, 8123, 8888, 9091, 8081, 8090, 3001)
HTTPS_PORTS = {443, 8443, 8920, 5001}
_PORT_RE = re.compile(r"(?:(?P<ip>[0-9a-fA-F.:\[\]]+):)?(?P<public>\d{1,5})->(?P<private>\d{1,5})/(?P<proto>tcp|udp)")


def _now() -> int:
    return int(time.time())


def pick_port(ports: list[dict[str, Any]]) -> tuple[int, int] | None:
    """(public, private) for the port most likely to be the web UI."""
    tcp = []
    for port in ports:
        if str(port.get("type", "tcp")).lower() != "tcp":
            continue
        try:
            public = int(port.get("public_port"))
            private = int(port.get("private_port") or public)
        except (TypeError, ValueError):
            continue
        if 1 <= public <= 65535 and (public, private) not in tcp:
            tcp.append((public, private))
    if not tcp:
        return None
    for preferred in WEB_PORTS:
        for public, private in tcp:
            if private == preferred:
                return public, private
    return sorted(tcp)[0]


def parse_ps_ports(text: str) -> list[dict[str, Any]]:
    """Ports from `docker ps --format json` ("0.0.0.0:8096->8096/tcp, ...")."""
    result = []
    for match in _PORT_RE.finditer(text or ""):
        item = {"public_port": int(match["public"]), "private_port": int(match["private"]), "type": match["proto"]}
        if item not in result:
            result.append(item)
    return result


def _make_url(host: str, port: int, private_port: int, scheme: str | None = None) -> str:
    scheme = scheme or ("https" if private_port in HTTPS_PORTS or port in HTTPS_PORTS else "http")
    try:
        authority = f"[{host}]" if ipaddress.ip_address(host).version == 6 else host
    except ValueError:
        authority = host
    return f"{scheme}://{authority}:{port}"


def _host_of(url: str | None) -> tuple[str, int | None]:
    try:
        parts = urlsplit(url or "")
        return (parts.hostname or "").lower(), parts.port
    except ValueError:
        return "", None


class AutoContainerCards:
    def __init__(self, app_db: Any, db_path: Path, navigation: Any, reconciliation: Any, *,
                 engine_getter=lambda: None, remote_manager_getter=lambda: None, address_store_getter=lambda: None,
                 protected_names_getter=lambda: []):
        self.app_db = app_db
        self.db_path = Path(db_path)
        self.navigation = navigation
        self.reconciliation = reconciliation
        self.engine_getter = engine_getter
        self.remote_manager_getter = remote_manager_getter
        self.address_store_getter = address_store_getter
        self.protected_names_getter = protected_names_getter
        self._lock = threading.Lock()
        self._agent_jobs: dict[str, str] = {}
        self._declared: dict[str, list[dict[str, Any]]] = {}
        self._task: asyncio.Task | None = None
        self.last_result: dict[str, Any] | None = None
        self._initialize()

    # ---- storage -------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _initialize(self) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS auto_container_cards(
                node_id TEXT NOT NULL, container_name TEXT NOT NULL, container_id TEXT NOT NULL DEFAULT '',
                card_id TEXT, state TEXT NOT NULL DEFAULT '', dismissed INTEGER NOT NULL DEFAULT 0,
                last_seen INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(node_id, container_name))""")

    def settings(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.app_db.get_setting(SETTING_KEY, "") or "{}")
        except ValueError:
            raw = {}
        value = dict(DEFAULTS)
        if isinstance(raw, dict):
            value.update({key: raw[key] for key in DEFAULTS if key in raw})
        value["scan_interval_seconds"] = max(60, min(int(value["scan_interval_seconds"]), 3600))
        value["group_name"] = str(value["group_name"] or DEFAULTS["group_name"]).strip()[:64] or DEFAULTS["group_name"]
        value["group_mode"] = value["group_mode"] if value["group_mode"] in GROUP_MODES else DEFAULTS["group_mode"]
        value["enabled"] = bool(value["enabled"])
        value["remote_nodes"] = bool(value["remote_nodes"])
        return value

    def save_settings(self, changes: dict[str, Any]) -> dict[str, Any]:
        value = self.settings()
        for key in DEFAULTS:
            if key in changes and changes[key] is not None:
                value[key] = changes[key]
        self.app_db.set_setting(SETTING_KEY, json.dumps(value, ensure_ascii=False))
        return self.settings()

    # ---- helpers -------------------------------------------------------
    def _internal_host(self) -> tuple[str, str]:
        store = self.address_store_getter()
        if store is not None:
            try:
                policy = store.get_policy("local")
                if policy.get("internal_host"):
                    return policy["internal_host"], policy.get("internal_scheme") or ""
            except Exception:
                pass
        candidate = os.environ.get("NAS_IP", "").strip()
        try:
            ipaddress.ip_address(candidate)
            return candidate, ""
        except ValueError:
            return "", ""

    def _group_id(self, name: str, cache: dict[str, str], order: int = 0) -> str | None:
        key = name.casefold()
        if key in cache:
            return cache[key]
        for group in self.navigation.list_groups(include_hidden=True):
            if group["name"].casefold() == key:
                cache[key] = group["group_id"]
                return group["group_id"]
        try:
            created = self.navigation.create_group(name, order, True)
        except NavigationError:
            return None
        self._remember_group(created["group_id"])
        cache[key] = created["group_id"]
        return created["group_id"]

    def _own_groups(self) -> list[str]:
        """Groups a scan created; only these are removed again once empty."""
        try:
            value = json.loads(self.app_db.get_setting(GROUPS_KEY, "") or "[]")
        except ValueError:
            value = []
        return [str(item) for item in value] if isinstance(value, list) else []

    def _remember_group(self, group_id: str) -> None:
        own = self._own_groups()
        if group_id not in own:
            self.app_db.set_setting(GROUPS_KEY, json.dumps([*own, group_id]))

    def _placement(self, name: str, image: str, project: str, settings: dict[str, Any], groups: dict[str, str],
                   taken_titles: set[str]) -> dict[str, Any]:
        """Group, title and icon for a container of this NAS."""
        known = app_catalog.match(name, image)
        mode = settings["group_mode"]
        if mode == "single":
            group, order = settings["group_name"], 0
        elif mode == "purpose" and known:
            group, order = app_catalog.purpose_group(known["purpose"])
        elif project:
            group, order = project[:64], PROJECT_ORDER
        else:
            group, order = app_catalog.OTHER_GROUP[:2]
        title = known["title"] if known and known["title"].casefold() not in taken_titles else name
        return {"group_id": self._group_id(group, groups, order), "title": title[:120], "icon_ref": known["icon_ref"] if known else None,
                "purpose": known["purpose"] if known else None}

    def _sort_existing(self, cards: list[dict[str, Any]], candidates: list[dict[str, Any]], settings: dict[str, Any],
                       groups: dict[str, str], result: dict[str, Any]) -> None:
        """Re-sorts automatic cards after the grouping rule changed or their app became known, including
        cards made before 11.0.0-alpha.8, which all went into one group. Only
        the parts the user has not touched move."""
        by_card = {item["card_id"]: item for item in candidates if item.get("card_id")}
        default_group = next((group["group_id"] for group in self.navigation.list_groups(include_hidden=True)
                              if group["name"].casefold() == settings["group_name"].casefold()), None)
        for card in cards:
            card_settings = card.get("settings") if isinstance(card.get("settings"), dict) else {}
            auto = card_settings.get("auto") if isinstance(card_settings.get("auto"), dict) else None
            candidate = by_card.get(card["card_id"])
            if not auto or not candidate:
                continue
            # An update may know apps that were unknown when their tile was made.
            learned = not auto.get("purpose") and app_catalog.match(candidate["name"], candidate.get("image", ""))
            if auto.get("group_mode") == settings["group_mode"] and not learned:
                continue
            placed = auto.get("placed") if isinstance(auto.get("placed"), dict) else {
                "group_id": default_group, "title": candidate["name"], "icon_ref": None}
            metadata = candidate.get("metadata") if isinstance(candidate.get("metadata"), dict) else {}
            taken = {str(other["title"]).casefold() for other in cards if other["card_id"] != card["card_id"]}
            wanted = self._placement(candidate["name"], candidate.get("image", ""), str(metadata.get("compose_project") or ""), settings, groups, taken)
            changes = {key: wanted[key] for key in ("group_id", "title", "icon_ref")
                       if card.get(key) == placed.get(key) and card.get(key) != wanted[key]}
            changes["settings"] = {**card_settings, "auto": {**auto, "group_mode": settings["group_mode"], "purpose": wanted["purpose"], "image": candidate.get("image", ""),
                                                             "placed": {key: changes.get(key, placed.get(key)) for key in ("group_id", "title", "icon_ref")}}}
            try:
                card.update(self.navigation.update_card(card["card_id"], changes))
            except NavigationError as exc:
                result["errors"].append({"node_id": "local", "name": candidate["name"], "code": exc.code})
                continue
            result["sorted"] += 1

    def _drop_empty_groups(self) -> None:
        used = {card.get("group_id") for card in self.navigation.list_cards(include_hidden=True)}
        settings = self.settings()
        own = self._own_groups()
        kept = []
        for group in self.navigation.list_groups(include_hidden=True):
            mine = group["group_id"] in own or (settings["group_mode"] != "single" and group["name"] == DEFAULTS["group_name"])
            if mine and group["group_id"] not in used:
                try:
                    self.navigation.delete_group(group["group_id"])
                    continue
                except NavigationError:
                    pass
            if group["group_id"] in own:
                kept.append(group["group_id"])
        if kept != own:
            self.app_db.set_setting(GROUPS_KEY, json.dumps(kept))

    def _adoptable(self, cards: list[dict[str, Any]], hosts: set[str], port: int) -> dict[str, Any] | None:
        for card in cards:
            if card.get("card_type") != "custom":
                continue
            settings = card.get("settings") if isinstance(card.get("settings"), dict) else {}
            if settings.get("container"):
                continue
            host, card_port = _host_of(card.get("internal_url"))
            if card_port == port and host in hosts:
                return card
        return None

    def _protected(self) -> set[str]:
        try:
            return {str(name).casefold() for name in self.protected_names_getter()}
        except Exception:
            return set()

    # ---- scanning ------------------------------------------------------
    def scan(self) -> dict[str, Any]:
        with self._lock:
            started = time.monotonic()
            result: dict[str, Any] = {"started_at": _now(), "created": [], "linked": [], "removed": 0, "restored": 0, "sorted": 0,
                                      "dismissed": 0, "nodes": {}, "errors": []}
            groups: dict[str, str] = {}
            try:
                self._scan_local(result, groups)
            except Exception as exc:  # keep remote scanning going
                result["errors"].append({"node_id": "local", "code": getattr(exc, "code", type(exc).__name__)})
            if self.settings()["remote_nodes"]:
                manager = self.remote_manager_getter()
                if manager is not None:
                    try:
                        nodes = manager.list_nodes()
                    except Exception:
                        nodes = []
                    for node in nodes:
                        if not node.get("enabled", True) or node.get("revoked_at"):
                            continue
                        try:
                            self._scan_remote(manager, node, result, groups)
                        except Exception as exc:
                            result["errors"].append({"node_id": node.get("node_id"), "code": getattr(exc, "code", type(exc).__name__)})
            result["duration_ms"] = round((time.monotonic() - started) * 1000)
            self.last_result = result
            if result["created"] or result["linked"]:
                LOG.info("Automatic container cards: %d created, %d linked", len(result["created"]), len(result["linked"]))
            return result

    def _scan_local(self, result: dict[str, Any], groups: dict[str, str]) -> None:
        engine = self.engine_getter()
        if engine is None or not getattr(engine, "enabled", True):
            result["nodes"]["local"] = "docker_unavailable"
            return
        outcome = self.reconciliation.reconcile(engine, apply=True)
        if not outcome.get("available"):
            result["nodes"]["local"] = outcome.get("state", "unavailable")
            return
        result["nodes"]["local"] = "ok"
        from app.services.docker_container_ops import is_management_container
        protected = self._protected()
        host, scheme = self._internal_host()
        hosts = {item for item in (host.lower(), "localhost", "127.0.0.1") if item}
        settings = self.settings()
        cards = self.navigation.list_cards(include_hidden=True)
        card_ids = {card["card_id"] for card in cards}
        candidates = self.reconciliation.list_candidates(limit=200)
        self._sort_existing(cards, candidates, settings, groups, result)
        titles = {str(card["title"]).casefold() for card in cards}

        for candidate in candidates:
            card_id = candidate.get("card_id")
            if candidate["lifecycle_state"] == "accepted" and card_id and card_id not in card_ids:
                # The user deleted this card: remember the choice.
                self.reconciliation.discovery_store.set_lifecycle(candidate["candidate_id"], "ignored")
                result["dismissed"] += 1
                continue
            if candidate["lifecycle_state"] == "accepted" and card_id:
                self._mark_presence(next(card for card in cards if card["card_id"] == card_id), candidate["presence_state"] != "active", result)
                continue
            if candidate["lifecycle_state"] != "pending" or candidate["presence_state"] != "active" or candidate.get("hidden_by_label"):
                continue
            if is_management_container(candidate["container_id"], candidate.get("name", "")):
                continue
            metadata = candidate.get("metadata") if isinstance(candidate.get("metadata"), dict) else {}
            port = pick_port(metadata.get("ports") or []) or self._declared_port(engine, candidate)
            if port is None and not candidate.get("suggested_internal_url"):
                continue
            if not settings["enabled"]:
                continue
            adopt = self._adoptable(cards, hosts, port[0]) if port and hosts else None
            if adopt is not None:
                self._link(adopt, "local", candidate["container_id"], candidate["name"])
                self.reconciliation.discovery_store.set_lifecycle(candidate["candidate_id"], "accepted", card_id=adopt["card_id"])
                result["linked"].append({"node_id": "local", "name": candidate["name"], "card": adopt["title"]})
                continue
            url = candidate.get("suggested_internal_url")
            if not url and port and host:
                url = _make_url(host, port[0], port[1], scheme or None)
            placed = self._placement(candidate["name"], candidate.get("image", ""), str(metadata.get("compose_project") or ""), settings, groups, titles)
            # Labels on the container win over the catalog.
            if candidate["title"] != candidate["name"]:
                placed["title"] = candidate["title"]
            if candidate.get("icon_ref"):
                placed["icon_ref"] = candidate["icon_ref"]
            changes = {key: placed[key] for key in ("group_id", "title", "icon_ref")}
            if candidate.get("group_name"):
                changes["group_id"] = placed["group_id"] = self._group_id(candidate["group_name"], groups, PROJECT_ORDER)
            try:
                accepted = self.reconciliation.accept(candidate["candidate_id"], changes, auto=True)
            except Exception as exc:
                result["errors"].append({"node_id": "local", "name": candidate["name"], "code": getattr(exc, "code", type(exc).__name__)})
                continue
            card = accepted.get("card") or {}
            if not card.get("card_id"):
                continue
            titles.add(str(card.get("title") or "").casefold())
            card_settings = dict(card.get("settings") or {})
            card_settings["container"] = {"node_id": "local", "name": candidate["name"]}
            card_settings["auto"] = {"created_at": _now(), "protected": candidate["name"].casefold() in protected, "group_mode": settings["group_mode"],
                                     "purpose": placed["purpose"], "image": candidate.get("image", ""), "placed": changes}
            update: dict[str, Any] = {"settings": card_settings}
            if url and not card.get("internal_url"):
                card_settings["addressing"] = {**(card_settings.get("addressing") or {}), "internal_url_source": "auto"}
                update.update({"internal_url": url, "url_source": "auto"})
            try:
                self.navigation.update_card(card["card_id"], update)
            except NavigationError:
                pass
            result["created"].append({"node_id": "local", "name": candidate["name"], "card_id": card["card_id"]})
        self._drop_empty_groups()

    def _declared_port(self, engine: Any, candidate: dict[str, Any]) -> tuple[int, int] | None:
        """The web port of a container that is stopped or uses the host's network."""
        container_id = candidate["container_id"]
        if container_id not in self._declared:
            try:
                ports = engine.declared_ports(container_id)
            except Exception:  # it may be gone again; the next scan asks once more
                return None
            if len(self._declared) > 500:
                self._declared.clear()
            self._declared[container_id] = ports
        return pick_port(self._declared[container_id])

    def _link(self, card: dict[str, Any], node_id: str, container_id: str, name: str) -> None:
        settings = dict(card.get("settings") or {})
        settings["container"] = {"node_id": node_id, "container_id": container_id, "name": name, "linked_at": _now()}
        self.navigation.update_card(card["card_id"], {"settings": settings})

    def _mark_presence(self, card: dict[str, Any], missing: bool, result: dict[str, Any]) -> None:
        settings = dict(card.get("settings") or {})
        auto = dict(settings.get("auto") or {})
        if bool(auto.get("removed")) == missing:
            return
        auto["removed"] = missing
        auto["removed_at" if missing else "restored_at"] = _now()
        settings["auto"] = auto
        try:
            self.navigation.update_card(card["card_id"], {"settings": settings})
        except NavigationError:
            return
        result["removed" if missing else "restored"] += 1

    # ---- remote nodes --------------------------------------------------
    def _remote_items(self, manager: Any, node: dict[str, Any]) -> list[dict[str, Any]] | None:
        node_id = node["node_id"]
        if node.get("transport") == "ssh":
            return manager.docker_containers(node_id).get("items", [])
        # Agent nodes answer through jobs: read the last finished listing, ask for the next one.
        items = None
        job_id = self._agent_jobs.pop(node_id, None)
        if job_id:
            try:
                job = manager.get_agent_job(node_id, job_id)
                if job.get("status") in {"succeeded", "completed", "done"}:
                    items = (job.get("result") or {}).get("items")
                elif job.get("status") in {"queued", "running", "claimed"}:
                    self._agent_jobs[node_id] = job_id
                    return None
            except Exception:
                items = None
        try:
            created = manager.create_agent_job(node_id, "docker.list", {})
            if created.get("job_id"):
                self._agent_jobs[node_id] = created["job_id"]
        except Exception:
            pass
        return items

    def _scan_remote(self, manager: Any, node: dict[str, Any], result: dict[str, Any], groups: dict[str, str]) -> None:
        node_id = node["node_id"]
        items = self._remote_items(manager, node)
        if items is None:
            result["nodes"][node_id] = "waiting"
            return
        result["nodes"][node_id] = "ok"
        settings = self.settings()
        host = str(node.get("host") or "").strip()
        cards = {card["card_id"]: card for card in self.navigation.list_cards(include_hidden=True)}
        seen: set[str] = set()
        with closing(self._connect()) as conn, conn:
            tracked = {row["container_name"]: dict(row) for row in conn.execute("SELECT * FROM auto_container_cards WHERE node_id=?", (node_id,))}
            for raw in items[:300]:
                if not isinstance(raw, dict):
                    continue
                name = str(raw.get("Names") or raw.get("name") or "").split(",")[0].strip().lstrip("/")[:160]
                container_id = str(raw.get("ID") or raw.get("id") or "").lower()
                if not name or not re.fullmatch(r"[a-f0-9]{12,64}", container_id):
                    continue
                seen.add(name)
                state = str(raw.get("State") or "")[:40]
                record = tracked.get(name)
                if record and record["dismissed"]:
                    continue
                if record and record["card_id"]:
                    card = cards.get(record["card_id"])
                    if card is None:
                        conn.execute("UPDATE auto_container_cards SET dismissed=1 WHERE node_id=? AND container_name=?", (node_id, name))
                        result["dismissed"] += 1
                        continue
                    if record["container_id"] != container_id and card.get("card_type") == "container":
                        try:
                            self.navigation.rebind_container(card["card_id"], container_id)
                        except (NavigationError, AttributeError):
                            pass
                    self._mark_presence(card, False, result)
                    conn.execute("UPDATE auto_container_cards SET container_id=?,state=?,last_seen=? WHERE node_id=? AND container_name=?",
                                 (container_id, state, _now(), node_id, name))
                    continue
                port = pick_port(parse_ps_ports(str(raw.get("Ports") or "")))
                if port is None or not settings["enabled"]:
                    continue
                url = _make_url(host, port[0], port[1]) if host else None
                group = self._group_id(f"{node.get('name') or node_id} {settings['group_name']}"[:64], groups, PROJECT_ORDER + 20)
                image = str(raw.get("Image") or raw.get("image") or "")[:256]
                known = app_catalog.match(name, image) or {}
                try:
                    card = self.navigation.create_card({
                        "card_type": "container", "node_id": node_id, "container_id": container_id, "title": known.get("title") or name[:120],
                        "group_id": group, "icon_ref": known.get("icon_ref"), "internal_url": url, "url_source": "auto" if url else "manual",
                        "settings": {"auto": {"created_at": _now(), "purpose": known.get("purpose"), "image": image}, "container": {"node_id": node_id, "name": name},
                                     "addressing": {"internal_url_source": "auto"} if url else {}},
                    })
                except NavigationError as exc:
                    result["errors"].append({"node_id": node_id, "name": name, "code": exc.code})
                    continue
                conn.execute("INSERT OR REPLACE INTO auto_container_cards(node_id,container_name,container_id,card_id,state,dismissed,last_seen) VALUES(?,?,?,?,?,0,?)",
                             (node_id, name, container_id, card["card_id"], state, _now()))
                result["created"].append({"node_id": node_id, "name": name, "card_id": card["card_id"]})
            for name, record in tracked.items():
                if name not in seen and record["card_id"] and not record["dismissed"] and record["card_id"] in cards:
                    self._mark_presence(cards[record["card_id"]], True, result)

    # ---- background loop -----------------------------------------------
    async def run_forever(self) -> None:
        await asyncio.sleep(20)
        while True:
            try:
                if self.settings()["enabled"]:
                    await asyncio.to_thread(self.scan)
            except Exception:
                LOG.exception("Automatic container card scan failed")
            await asyncio.sleep(self.settings()["scan_interval_seconds"])

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self.run_forever())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None
