"""Home-page cards show the state, CPU and memory of their containers."""
from __future__ import annotations

import ast
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.services import container_status as cs
from app.services.container_status import ContainerStatus, health_of, parse_cli_stats, parse_size, state_from_status
from app.services.remote_nodes.protocol import validate_job
from app.services.remote_nodes.store import RemoteNodeStore

ROOT = Path(__file__).resolve().parents[1]
RUNNING = "a" * 64
STOPPED = "b" * 64


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


class FakeEngine:
    enabled = True

    def __init__(self):
        self.stats_calls = []
        self.list_calls = 0

    def list_containers(self, limit=100):
        self.list_calls += 1
        return {"items": [
            {"id": RUNNING, "names": ["jellyfin"], "state": "running", "status": "Up 3 hours (healthy)"},
            {"id": STOPPED, "names": ["old-app"], "state": "exited", "status": "Exited (0) 2 days ago"},
        ]}

    def container_stats(self, container_id):
        self.stats_calls.append(container_id)
        return {"container_id": container_id, "stats": {
            "cpu": {"percent": 3.25}, "memory": {"working_set_bytes": 157286400, "percent": 2.0}}}


def card(card_id, **fields):
    base = {"card_id": card_id, "card_type": "custom", "node_id": "local", "container_id": None, "settings": {}}
    base.update(fields)
    return base


class ParsingTests(unittest.TestCase):
    def test_docker_cli_text(self):
        self.assertEqual(health_of("Up 2 hours (healthy)"), "healthy")
        self.assertEqual(health_of("Up 5 seconds (health: starting)"), "starting")
        self.assertEqual(health_of("Up 1 minute (unhealthy)"), "unhealthy")
        self.assertIsNone(health_of("Up 2 hours"))
        self.assertEqual(state_from_status("Up 2 hours (Paused)"), "paused")
        self.assertEqual(state_from_status("Up 2 hours"), "running")
        self.assertEqual(state_from_status("Exited (137) 3 days ago"), "exited")
        self.assertEqual(state_from_status("Restarting (1) 5 seconds ago"), "restarting")
        self.assertEqual(parse_size("120MiB"), 120 * 1024 ** 2)
        self.assertEqual(parse_size("1.5GB"), 1_500_000_000)
        self.assertIsNone(parse_size("--"))
        stats = parse_cli_stats({"CPUPerc": "12.50%", "MemUsage": "120MiB / 7.6GiB", "MemPerc": "1.54%"})
        self.assertEqual(stats, {"cpu_percent": 12.5, "memory_bytes": 120 * 1024 ** 2, "memory_percent": 1.54})

    def test_which_container_a_card_shows(self):
        self.assertEqual(ContainerStatus.target(card("1", card_type="container", container_id=RUNNING,
                                                     settings={"container": {"node_id": "local", "name": "jellyfin"}})),
                         ("local", RUNNING, "jellyfin"))
        self.assertEqual(ContainerStatus.target(card("2", settings={"container": {"node_id": "local", "container_id": RUNNING[:12], "name": "jf"}})),
                         ("local", RUNNING[:12], "jf"))
        self.assertEqual(ContainerStatus.target(card("3", card_type="container", node_id="node-9", container_id=STOPPED,
                                                     settings={"container": {"node_id": "node-9", "name": "emby"}})),
                         ("node-9", STOPPED, "emby"))
        self.assertIsNone(ContainerStatus.target(card("4")))
        self.assertIsNone(ContainerStatus.target(card("5", settings={"container": {"node_id": "local"}})))


class LocalTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.engine = FakeEngine()
        self.service = ContainerStatus(lambda: self.engine, lambda: None, clock=self.clock)

    def test_state_comes_at_once_and_usage_after_sampling(self):
        cards = [card("run", card_type="container", container_id=RUNNING, settings={"container": {"name": "jellyfin"}}),
                 card("stop", settings={"container": {"node_id": "local", "name": "old-app"}}),
                 card("short", settings={"container": {"node_id": "local", "container_id": RUNNING[:12]}}),
                 card("gone", settings={"container": {"node_id": "local", "name": "deleted"}, "auto": {"removed": 1}}),
                 card("plain")]
        first = self.service.for_cards(cards)
        self.assertEqual(first["run"]["state"], "running")
        self.assertEqual(first["run"]["health"], "healthy")
        self.assertNotIn("cpu_percent", first["run"])
        self.assertEqual(first["stop"]["state"], "exited")
        self.assertEqual(first["short"]["state"], "running")
        self.assertEqual(first["gone"]["state"], "removed")
        self.assertNotIn("plain", first)

        self.service.tick()
        self.assertEqual(self.engine.stats_calls, [RUNNING])  # only the running one, once
        second = self.service.for_cards(cards)
        self.assertEqual(second["run"]["cpu_percent"], 3.25)
        self.assertEqual(second["run"]["memory_bytes"], 157286400)
        self.assertNotIn("cpu_percent", second["stop"])

    def test_list_is_cached_and_sampling_stops_when_nobody_looks(self):
        cards = [card("run", card_type="container", container_id=RUNNING)]
        self.service.for_cards(cards)
        self.service.for_cards(cards)
        self.assertEqual(self.engine.list_calls, 1)
        self.service.tick()
        self.clock.now += cs.WANTED_SECONDS + 1
        calls = len(self.engine.stats_calls)
        self.service.tick()
        self.assertEqual(len(self.engine.stats_calls), calls)

    def test_docker_off_means_unknown(self):
        self.engine.enabled = False
        result = self.service.for_cards([card("run", card_type="container", container_id=RUNNING)])
        self.assertEqual(result["run"]["state"], "unknown")


class FakeSSHManager:
    def __init__(self):
        self.calls = 0

    def get_node(self, node_id):
        return {"node_id": node_id, "transport": "ssh"}

    def docker_status(self, node_id):
        self.calls += 1
        return {"node_id": node_id,
                "items": [{"ID": "c" * 64, "Names": "emby", "Status": "Up 2 days (unhealthy)"},
                          {"ID": "d" * 64, "Names": "qb", "State": "exited", "Status": "Exited (1) 1 hour ago"}],
                "stats": [{"Name": "emby", "ID": "c" * 64, "CPUPerc": "40.00%", "MemUsage": "1GiB / 8GiB", "MemPerc": "12.5%"}]}


class FakeAgentManager:
    def __init__(self, capabilities):
        self.capabilities = capabilities
        self.jobs = {}
        self.created = []

    def get_node(self, node_id):
        return {"node_id": node_id, "transport": "agent", "capabilities": self.capabilities}

    def create_agent_job(self, node_id, job_type, payload):
        job_id = f"job-{len(self.created)}"
        self.created.append(job_type)
        self.jobs[job_id] = {"status": "queued", "job_type": job_type}
        return {"job_id": job_id}

    def get_agent_job(self, node_id, job_id):
        return self.jobs[job_id]

    def finish_all(self):
        for job in self.jobs.values():
            if job["status"] == "queued":
                job["status"] = "succeeded"
                job["result"] = ({"items": [{"ID": "e" * 64, "Names": "emby", "State": "running", "Status": "Up 1 hour"}]}
                                 if job["job_type"] == "docker.list" else
                                 {"stats": [{"Name": "emby", "CPUPerc": "5%", "MemUsage": "300MiB / 2GiB", "MemPerc": "14.6%"}]})


class RemoteTests(unittest.TestCase):
    def test_ssh_node_reports_state_health_and_usage(self):
        clock, manager = Clock(), FakeSSHManager()
        service = ContainerStatus(lambda: None, lambda: manager, clock=clock)
        cards = [card("emby", card_type="container", node_id="n1", container_id="c" * 64, settings={"container": {"node_id": "n1", "name": "emby"}}),
                 card("qb", card_type="container", node_id="n1", container_id="d" * 64, settings={"container": {"node_id": "n1", "name": "qb"}})]
        self.assertEqual(service.for_cards(cards)["emby"]["state"], "pending")
        service.tick()
        result = service.for_cards(cards)
        self.assertEqual(result["emby"]["state"], "running")
        self.assertEqual(result["emby"]["health"], "unhealthy")
        self.assertEqual(result["emby"]["cpu_percent"], 40.0)
        self.assertEqual(result["emby"]["memory_bytes"], 1024 ** 3)
        self.assertEqual(result["qb"]["state"], "exited")
        service.tick()
        self.assertEqual(manager.calls, 1)  # not again before SSH_SECONDS
        clock.now += cs.SSH_SECONDS
        service.for_cards(cards)
        service.tick()
        self.assertEqual(manager.calls, 2)

    def test_agent_node_uses_jobs_and_stats_only_when_advertised(self):
        for capabilities, expect_stats in ((["docker.list", "docker.stats"], True), (["docker.list"], False)):
            clock, manager = Clock(), FakeAgentManager(capabilities)
            service = ContainerStatus(lambda: None, lambda: manager, clock=clock)
            cards = [card("emby", card_type="container", node_id="a1", container_id="e" * 64, settings={"container": {"node_id": "a1", "name": "emby"}})]
            service.for_cards(cards)
            service.tick()
            self.assertEqual(manager.created, ["docker.list", "docker.stats"] if expect_stats else ["docker.list"])
            service.tick()  # still waiting: no duplicate jobs
            self.assertEqual(len(manager.created), 2 if expect_stats else 1)
            manager.finish_all()
            clock.now += cs.TICK_SECONDS
            service.tick()
            result = service.for_cards(cards)["emby"]
            self.assertEqual(result["state"], "running")
            self.assertEqual("cpu_percent" in result, expect_stats)
            created = len(manager.created)
            service.tick()
            self.assertEqual(len(manager.created), created)  # next round only after AGENT_SECONDS
            clock.now += cs.AGENT_SECONDS
            service.for_cards(cards)
            service.tick()
            self.assertGreater(len(manager.created), created)


class AgentSideTests(unittest.TestCase):
    def test_stats_job_is_allowed_and_agent_advertises_it(self):
        self.assertEqual(validate_job("docker.stats", {}), {})
        source = (ROOT / "remote-agent/agent.py").read_text(encoding="utf-8")
        self.assertIn('VERSION = "1.1.0"', source)
        self.assertEqual(source.count('"docker.stats"'), 3)  # two capability lists and the handler
        # Every Docker call honours the configured binary.
        tree = ast.parse(source)
        literal_docker = [node for node in ast.walk(tree) if isinstance(node, ast.List)
                          and node.elts and isinstance(node.elts[0], ast.Constant) and node.elts[0].value == "docker"]
        self.assertEqual(literal_docker, [])

    def test_old_finished_jobs_are_pruned(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = RemoteNodeStore(tmp)
            enrollment = store.create_enrollment("NAS", "admin", 900)
            node = store.consume_enrollment(enrollment["token"], hostname="nas", platform="linux", architecture="x86_64",
                                            version="1.1.0", capabilities=["docker.list", "docker.stats"], telemetry={})["node_id"]
            old = store.create_agent_job(node, "docker.list", {})
            store.claim_agent_job(node)
            store.finish_agent_job(node, old["job_id"], success=True, result={"items": [{"x": "y" * 1000}]})
            pending = store.create_agent_job(node, "docker.stats", {})
            with sqlite3.connect(store.path) as db:
                db.execute("UPDATE remote_agent_jobs SET created_at=created_at-7200")
            store.create_agent_job(node, "docker.list", {})
            self.assertIsNone(store.get_agent_job(node, old["job_id"]))
            self.assertIsNotNone(store.get_agent_job(node, pending["job_id"]))  # queued jobs stay

    def test_routine_reads_are_not_audited(self):
        from app.services.remote_nodes.manager import RemoteNodeManager
        with tempfile.TemporaryDirectory() as tmp:
            manager = RemoteNodeManager(tmp)
            enrollment = manager.store.create_enrollment("NAS", "admin", 900)
            node = manager.store.consume_enrollment(enrollment["token"], hostname="nas", platform="linux", architecture="x86_64",
                                                    version="1.1.0", capabilities=["docker.list", "docker.info"], telemetry={})["node_id"]
            audited = []
            manager.audit = lambda **kwargs: audited.append(kwargs["action"])
            for job_type in ("docker.list", "docker.info"):
                job = manager.create_agent_job(node, job_type, {})
                manager.agent_next_job(node)
                manager.agent_finish_job(node, job["job_id"], {"success": True, "result": {}})
            self.assertEqual(audited, ["agent.job.succeeded"])  # docker.info only


class DesktopApiTests(unittest.TestCase):
    def test_desktop_includes_container_state(self):
        from app.api import desktop as desktop_api
        service = ContainerStatus(lambda: FakeEngine(), lambda: None)
        app = FastAPI()
        app.state.container_status = service
        request = SimpleNamespace(app=app)
        cards = [card("run", card_type="container", container_id=RUNNING)]
        self.assertEqual(desktop_api._containers(request, cards)["run"]["state"], "running")
        app.state.container_status = None
        self.assertEqual(desktop_api._containers(request, cards), {})
        broken = mock.Mock()
        broken.for_cards.side_effect = RuntimeError("boom")
        app.state.container_status = broken
        self.assertEqual(desktop_api._containers(request, cards), {})

    def test_app_starts_the_sampler(self):
        import app.main as main
        # tests/conftest.py points the data directory at a temporary folder.
        self.assertNotEqual(str(main.settings.data_dir), "/data")
        with TestClient(main.app):
            self.assertIsInstance(main.app.state.container_status, ContainerStatus)
            self.assertIsNotNone(main.app.state.container_status._task)


if __name__ == "__main__":
    unittest.main()
