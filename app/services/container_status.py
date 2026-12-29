"""Live state, CPU and memory of the containers behind the home-page cards.

Sampling only runs while someone has the home page open: /api/desktop asks
for the containers it shows, and the background loop keeps those fresh while
the request is recent. The local container list is read on demand (one fast
call, cached briefly); CPU and memory come from Docker's stats, which take a
second or two per container, so they are sampled in the background. SSH
nodes answer one `docker ps` and one `docker stats` per round over a single
connection; Agent nodes answer jobs (CPU and memory need Agent 1.1.0).
"""
from __future__ import annotations

import asyncio
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

LOG = logging.getLogger("qnap.docker.status")

WANTED_SECONDS = 90
LOCAL_LIST_SECONDS = 10
LOCAL_STATS_SECONDS = 15
SSH_SECONDS = 30
AGENT_SECONDS = 60
MAX_LOCAL_STATS = 40
STATS_WORKERS = 4
TICK_SECONDS = 5

_UNITS = {"b": 1, "kb": 1000, "mb": 1000 ** 2, "gb": 1000 ** 3, "tb": 1000 ** 4,
          "kib": 1024, "mib": 1024 ** 2, "gib": 1024 ** 3, "tib": 1024 ** 4}
_SIZE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*([KMGT]?i?B)\s*$", re.IGNORECASE)
_PERCENT = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*%\s*$")
_HEX = re.compile(r"[a-f0-9]{12,64}")


def health_of(status: str) -> str | None:
    text = str(status or "").lower()
    for value in ("unhealthy", "healthy", "health: starting"):
        if f"({value})" in text:
            return "starting" if value == "health: starting" else value
    return None


def state_from_status(status: str) -> str:
    """Older Docker CLIs have no State column; derive it from the Status text."""
    text = str(status or "").strip().lower()
    if text.startswith("up"):
        return "paused" if "(paused)" in text else "running"
    for prefix, state in (("exited", "exited"), ("restarting", "restarting"), ("created", "created"),
                          ("dead", "dead"), ("removal", "removing")):
        if text.startswith(prefix):
            return state
    return "unknown"


def parse_size(text: str) -> int | None:
    match = _SIZE.match(str(text or ""))
    if not match:
        return None
    unit = _UNITS.get(match.group(2).lower())
    return int(float(match.group(1)) * unit) if unit else None


def parse_percent(text: str) -> float | None:
    match = _PERCENT.match(str(text or ""))
    return round(float(match.group(1)), 2) if match else None


def parse_cli_stats(item: dict[str, Any]) -> dict[str, Any]:
    """One line of `docker stats --format '{{json .}}'`."""
    usage = str(item.get("MemUsage") or "").split("/")[0]
    return {"cpu_percent": parse_percent(item.get("CPUPerc")), "memory_bytes": parse_size(usage),
            "memory_percent": parse_percent(item.get("MemPerc"))}


def _names(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(name).lstrip("/") for name in value if name]
    return [part.strip().lstrip("/") for part in str(value or "").split(",") if part.strip()]


class ContainerStatus:
    def __init__(self, engine_getter: Callable[[], Any], remote_manager_getter: Callable[[], Any],
                 clock: Callable[[], float] = time.time):
        self._engine = engine_getter
        self._remote = remote_manager_getter
        self._clock = clock
        self._lock = threading.RLock()
        self._wanted_local: dict[str, float] = {}
        self._wanted_nodes: dict[str, float] = {}
        self._local: dict[str, Any] = {"at": 0.0, "by_id": {}, "by_name": {}, "error": None}
        self._local_stats: dict[str, dict[str, Any]] = {}
        self._local_stats_at = 0.0
        self._nodes: dict[str, dict[str, Any]] = {}
        self._agent_jobs: dict[tuple[str, str], str] = {}
        self._requested: dict[str, float] = {}
        self._wake = threading.Event()
        self._task: asyncio.Task | None = None

    # ---- which container a card shows ---------------------------------
    @staticmethod
    def target(card: dict[str, Any]) -> tuple[str, str, str] | None:
        settings = card.get("settings") if isinstance(card.get("settings"), dict) else {}
        link = settings.get("container") if isinstance(settings.get("container"), dict) else {}
        if card.get("card_type") == "container":
            node = str(card.get("node_id") or "local")
        elif link:
            node = str(link.get("node_id") or "local")
        else:
            return None
        container_id = str(card.get("container_id") or link.get("container_id") or "").lower()
        if container_id and not _HEX.fullmatch(container_id):
            container_id = ""
        name = str(link.get("name") or "").strip()
        if not container_id and not name:
            return None
        return node, container_id, name

    # ---- answer for /api/desktop --------------------------------------
    def for_cards(self, cards: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        now = self._clock()
        targets = {}
        for card in cards:
            target = self.target(card)
            if target:
                targets[card["card_id"]] = (card, target)
        if not targets:
            return {}
        fresh_request = False
        with self._lock:
            for _card, (node, container_id, name) in targets.values():
                if node == "local":
                    key = container_id or f"name:{name}"
                    fresh_request |= key not in self._wanted_local
                    self._wanted_local[key] = now
                else:
                    fresh_request |= node not in self._wanted_nodes
                    self._wanted_nodes[node] = now
        if any(target[0] == "local" for _card, target in targets.values()):
            self._refresh_local_list(now)
        if fresh_request:
            self._wake.set()
        result = {}
        for card_id, (card, (node, container_id, name)) in targets.items():
            entry = self._local_entry(container_id, name) if node == "local" else self._node_entry(node, container_id, name)
            auto = (card.get("settings") or {}).get("auto") if isinstance(card.get("settings"), dict) else None
            removed = isinstance(auto, dict) and bool(auto.get("removed"))
            if entry is None:
                data = self._local if node == "local" else (self._nodes.get(node) or {})
                if data.get("error") or data.get("failed"):
                    entry = {"state": "unknown"}
                elif removed or data.get("at"):
                    entry = {"state": "removed"}
                else:
                    entry = {"state": "pending"}
            result[card_id] = {"node_id": node, **entry}
        return result

    def without_card(self, cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Containers no card stands for: stopped ones and those without a web page. Other nodes are
        included as far as they are being read."""
        linked = [target for target in map(self.target, cards) if target]
        self._refresh_local_list(self._clock())
        with self._lock:
            lists = {"local": dict(self._local["by_id"]), **{node: dict(data.get("by_id") or {}) for node, data in self._nodes.items() if node in self._wanted_nodes}}
            stats = dict(self._local_stats)
        found = []
        for node, entries in lists.items():
            ids = [container_id for where, container_id, _ in linked if where == node and container_id]
            names = {name for where, _, name in linked if where == node and name}
            for container_id, entry in entries.items():
                if entry["name"] in names or any(container_id.startswith(item) or item.startswith(container_id) for item in ids):
                    continue
                figures = stats.get(container_id) if node == "local" and entry["state"] == "running" else None
                found.append({"node_id": node, **{key: entry.get(key) for key in ("id", "name", "state", "health", "image")}, **(figures or {})})
        return sorted(found, key=lambda item: (item["state"] == "running", item["node_id"] != "local", str(item["name"]).casefold()))

    def forget_lists(self) -> None:
        """Something was just started or stopped: the next answer must not come from the short cache."""
        with self._lock:
            self._local["at"] = 0.0
            for node in self._requested:
                self._requested[node] = 0.0
            for data in self._nodes.values():
                data["at"] = 0.0
        self._wake.set()

    def want_node(self, node_id: str) -> None:
        """Keep sampling an SSH node (its host figures come with the container list)."""
        now = self._clock()
        with self._lock:
            fresh = node_id not in self._wanted_nodes
            self._wanted_nodes[node_id] = now
        if fresh:
            self._wake.set()

    def _local_entry(self, container_id: str, name: str) -> dict[str, Any] | None:
        with self._lock:
            found = None
            if container_id:
                found = self._local["by_id"].get(container_id)
                if found is None and len(container_id) < 64:
                    found = next((entry for full, entry in self._local["by_id"].items() if full.startswith(container_id)), None)
            if found is None and name:
                found = self._local["by_name"].get(name)
            if found is None:
                return None
            entry = {key: found[key] for key in ("state", "health", "id", "name")}
            stats = self._local_stats.get(found["id"])
            if stats and found["state"] == "running":
                entry.update(stats)
            entry["observed_at"] = int(self._local["at"])
            return entry

    def _node_entry(self, node: str, container_id: str, name: str) -> dict[str, Any] | None:
        with self._lock:
            data = self._nodes.get(node)
            if not data:
                return None
            found = data["by_name"].get(name) if name else None
            if found is None and container_id:
                found = next((entry for full, entry in data["by_id"].items()
                              if full.startswith(container_id) or container_id.startswith(full)), None)
            if found is None:
                return None
            entry = {key: found[key] for key in ("state", "health", "id", "name")}
            stats = data["stats"].get(found["name"]) or data["stats"].get(found["id"][:12])
            if stats and found["state"] == "running":
                entry.update(stats)
            entry["observed_at"] = int(data["at"])
            return entry

    # ---- local Docker -------------------------------------------------
    def _refresh_local_list(self, now: float) -> None:
        with self._lock:
            if now - self._local["at"] < LOCAL_LIST_SECONDS:
                return
            engine = self._engine()
            if engine is None or not getattr(engine, "enabled", False):
                self._local = {"at": now, "by_id": {}, "by_name": {}, "error": "docker_disabled"}
                return
            try:
                listing = engine.list_containers(limit=500)
            except Exception as exc:  # the socket can be briefly unavailable
                self._local = {"at": now, "by_id": {}, "by_name": {}, "error": type(exc).__name__}
                return
            by_id, by_name = {}, {}
            for item in listing.get("items") or []:
                container_id = str(item.get("id") or "").lower()
                if not _HEX.fullmatch(container_id):
                    continue
                names = _names(item.get("names"))
                entry = {"id": container_id, "name": names[0] if names else "",
                         "state": str(item.get("state") or "unknown"), "health": health_of(item.get("status", "")), "image": str(item.get("image") or "")[:256]}
                by_id[container_id] = entry
                for name in names:
                    by_name[name] = entry
            self._local = {"at": now, "by_id": by_id, "by_name": by_name, "error": None}

    def _local_wanted_running(self) -> list[str]:
        with self._lock:
            ids = []
            for key in self._wanted_local:
                entry = self._local["by_name"].get(key[5:]) if key.startswith("name:") else self._local["by_id"].get(key)
                if entry is None and not key.startswith("name:"):
                    entry = next((value for full, value in self._local["by_id"].items() if full.startswith(key)), None)
                if entry and entry["state"] == "running" and entry["id"] not in ids:
                    ids.append(entry["id"])
            return ids[:MAX_LOCAL_STATS]

    def refresh_local_stats(self) -> None:
        now = self._clock()
        self._refresh_local_list(now)
        engine = self._engine()
        ids = self._local_wanted_running()
        if engine is None or not ids:
            return

        def sample(container_id: str):
            try:
                stats = engine.container_stats(container_id)["stats"]
            except Exception:
                return container_id, None
            cpu = stats.get("cpu") or {}
            memory = stats.get("memory") or {}
            used = memory.get("working_set_bytes", memory.get("usage_bytes"))
            return container_id, {"cpu_percent": cpu.get("percent"),
                                  "memory_bytes": int(used) if isinstance(used, (int, float)) else None,
                                  "memory_percent": memory.get("percent")}

        with ThreadPoolExecutor(max_workers=STATS_WORKERS) as pool:
            results = dict(pool.map(sample, ids))
        with self._lock:
            for container_id, stats in results.items():
                if stats is not None:
                    self._local_stats[container_id] = stats
            alive = set(self._local["by_id"])
            for stale in [key for key in self._local_stats if key not in alive]:
                del self._local_stats[stale]
            self._local_stats_at = now

    # ---- remote nodes -------------------------------------------------
    def _store_node(self, node_id: str, items: list[dict[str, Any]], stats: list[dict[str, Any]] | None) -> None:
        by_name, by_id = {}, {}
        for raw in items:
            if not isinstance(raw, dict):
                continue
            names = _names(raw.get("Names") or raw.get("names"))
            container_id = str(raw.get("ID") or raw.get("id") or "").lower()
            status = str(raw.get("Status") or raw.get("status") or "")
            state = str(raw.get("State") or raw.get("state") or "").lower() or state_from_status(status)
            entry = {"id": container_id, "name": names[0] if names else "", "state": state, "health": health_of(status)}
            for name in names:
                by_name[name] = entry
            if container_id:
                by_id[container_id] = entry
        with self._lock:
            previous = (self._nodes.get(node_id) or {}).get("stats", {})
            self._nodes[node_id] = {"at": self._clock(), "by_name": by_name, "by_id": by_id, "stats": previous}
        if stats is not None:
            self._store_stats(node_id, stats)

    def _store_stats(self, node_id: str, stats: list[dict[str, Any]]) -> None:
        usage = {}
        for raw in stats:
            if not isinstance(raw, dict):
                continue
            parsed = parse_cli_stats(raw)
            for key in (str(raw.get("Name") or ""), str(raw.get("ID") or raw.get("Container") or "")[:12].lower()):
                if key:
                    usage[key] = parsed
        with self._lock:
            if node_id in self._nodes:
                self._nodes[node_id]["stats"] = usage

    def _collect(self, manager: Any, node_id: str, job_type: str) -> dict[str, Any] | None:
        key = (node_id, job_type)
        job_id = self._agent_jobs.get(key)
        if not job_id:
            return None
        try:
            job = manager.get_agent_job(node_id, job_id)
        except Exception:
            self._agent_jobs.pop(key, None)
            return None
        if job.get("status") in {"queued", "running"}:
            return None
        self._agent_jobs.pop(key, None)
        result = job.get("result") if job.get("status") == "succeeded" else None
        return result if isinstance(result, dict) else None

    def _request(self, manager: Any, node_id: str, job_type: str) -> None:
        try:
            created = manager.create_agent_job(node_id, job_type, {})
        except Exception:
            return
        if created.get("job_id"):
            self._agent_jobs[(node_id, job_type)] = created["job_id"]

    def refresh_agent(self, manager: Any, node: dict[str, Any], due: bool) -> None:
        node_id = node["node_id"]
        listed = self._collect(manager, node_id, "docker.list")
        usage = self._collect(manager, node_id, "docker.stats")
        if listed is not None and isinstance(listed.get("items"), list):
            self._store_node(node_id, listed["items"], None)
        if usage is not None and isinstance(usage.get("stats"), list):
            self._store_stats(node_id, usage["stats"])
        if due and not any(key[0] == node_id for key in self._agent_jobs):
            self._requested[node_id] = self._clock()
            self._request(manager, node_id, "docker.list")
            if "docker.stats" in set(node.get("capabilities") or []):
                self._request(manager, node_id, "docker.stats")

    def refresh_ssh(self, manager: Any, node_id: str) -> None:
        try:
            answer = manager.docker_status(node_id)
        except Exception as exc:
            LOG.debug("Container status from node %s failed: %s", node_id, type(exc).__name__)
            # Try again at the normal pace instead of every tick.
            with self._lock:
                data = self._nodes.setdefault(node_id, {"by_name": {}, "by_id": {}, "stats": {}, "failed": True})
                data["at"] = self._clock()
            return
        self._store_node(node_id, answer.get("items") or [], answer.get("stats") or [])

    # ---- background loop ----------------------------------------------
    def tick(self) -> None:
        now = self._clock()
        with self._lock:
            for table in (self._wanted_local, self._wanted_nodes):
                for key in [key for key, seen in table.items() if now - seen > WANTED_SECONDS]:
                    del table[key]
            local = bool(self._wanted_local)
            nodes = list(self._wanted_nodes)
        if local and now - self._local_stats_at >= LOCAL_STATS_SECONDS:
            self.refresh_local_stats()
        manager = self._remote()
        if manager is None:
            return
        for node_id in nodes:
            try:
                node = manager.get_node(node_id)
            except Exception:
                continue
            if node.get("transport") == "agent":
                self.refresh_agent(manager, node, now - self._requested.get(node_id, 0) >= AGENT_SECONDS)
            elif now - (self._nodes.get(node_id) or {}).get("at", 0) >= SSH_SECONDS:
                self.refresh_ssh(manager, node_id)

    async def run_forever(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self.tick)
            except Exception:
                LOG.exception("Container status sampling failed")
            await asyncio.to_thread(self._wake.wait, TICK_SECONDS)
            self._wake.clear()

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self.run_forever())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._wake.set()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None
