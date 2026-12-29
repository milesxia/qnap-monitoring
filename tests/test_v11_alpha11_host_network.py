"""Containers that answer only to the NAS itself: connections leave from the NAS's network when the panel can."""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from app.services import host_network
from app.services.integration_engine import diagnosis
from tests.test_v11_alpha10_connections import KEY, Emby

ROOT = Path(__file__).resolve().parents[1]
STREAM = (socket.AF_INET, socket.SOCK_STREAM, 6)


def lan_address() -> str:
    """An address of this machine that is not loopback."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("10.255.255.255", 1))
            return probe.getsockname()[0]
    except OSError:
        return ""


def can_separate() -> bool:
    if os.geteuid() or not shutil.which("unshare") or not lan_address():
        return False
    return subprocess.run(["unshare", "-n", "true"], capture_output=True, check=False).returncode == 0


class FakeSocket:
    def __init__(self, way: str, log: list, outcome):
        self.way, self.log, self.outcome, self.timeouts = way, log, outcome, []

    def settimeout(self, value):
        self.timeouts.append(value)

    def connect(self, address):
        self.log.append((self.way, address, self.timeouts[-1]))
        if self.outcome is not None:
            raise self.outcome

    def bind(self, address):
        return None

    def close(self):
        return None


class RouteTests(unittest.TestCase):
    def setUp(self):
        host_network._BEST.clear()
        self.log: list = []

    def connect(self, address: str, *, nas=None, container=None, state: str = "ready", timeout: float | None = 5.0, source=None) -> str:
        workshop = mock.Mock(state=lambda: state, socket=lambda *kind: FakeSocket("nas", self.log, nas))
        with mock.patch.object(host_network, "_WORKSHOP", workshop), mock.patch.object(host_network.socket, "socket", lambda *kind: FakeSocket("container", self.log, container)):
            return host_network.connect(*STREAM, (address, 8096), timeout, source).way

    def test_private_addresses_are_reached_from_the_nas(self):
        self.assertEqual(self.connect("192.168.2.210"), "nas")
        self.assertEqual([way for way, _, _ in self.log], ["nas"])
        self.assertLessEqual(self.log[0][2], 3.0, "the second way must keep some of the time")

    def test_the_container_is_the_second_way_and_is_remembered(self):
        self.assertEqual(self.connect("192.168.2.33", nas=TimeoutError()), "container")
        self.assertEqual(self.connect("192.168.2.33", nas=TimeoutError()), "container")
        self.assertEqual([way for way, _, _ in self.log], ["nas", "container", "container"])
        self.assertEqual(host_network.route_of("192.168.2.33", 8096), "container")

    def test_a_closed_port_is_not_asked_twice(self):
        with self.assertRaises(ConnectionRefusedError):
            self.connect("192.168.2.210", nas=ConnectionRefusedError())
        self.assertEqual(len(self.log), 1)

    def test_the_first_reason_is_reported(self):
        with self.assertRaises(TimeoutError):
            self.connect("192.168.2.210", nas=TimeoutError(), container=OSError(113, "x"))

    def test_loopback_and_public_addresses_never_use_the_nas(self):
        for address in ("127.0.0.1", "::1", "1.1.1.1", "169.254.1.1", "0.0.0.0"):
            with self.subTest(address):
                self.log.clear()
                self.assertEqual(self.connect(address), "container")
                self.assertEqual([way for way, _, _ in self.log], ["container"])

    def test_without_access_everything_is_as_before(self):
        for state in ("off", "same"):
            self.assertEqual(self.connect("192.168.2.210", state=state), "container")
        self.assertEqual(self.connect("192.168.2.210", timeout=None, state="off"), "container")

    def test_it_can_be_switched_off(self):
        with mock.patch.dict(os.environ, {"QNAP_HOST_NETWORK": "false"}):
            self.assertEqual(host_network._Workshop().state(), "off")
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"QNAP_HOST_PROC_ROOT": folder}):
            self.assertEqual(host_network._Workshop().state(), "off", "no /proc of the NAS, no way out")

    def test_the_advice_fits_what_the_panel_can_do(self):
        with mock.patch.object(host_network, "state", return_value="off"):
            self.assertIn("privileged", diagnosis.hint("TIMEOUT"))
        with mock.patch.object(host_network, "state", return_value="ready"):
            self.assertIn("NAS 本机", diagnosis.hint("TIMEOUT"))


class OpenerTests(unittest.TestCase):
    def test_no_opener_was_forgotten(self):
        """Every request that may go to a container of this NAS has to be able to leave from the NAS."""
        for path in sorted((ROOT / "app").rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            for line in text.splitlines():
                if "build_opener(" in line and path.name != "http.py":
                    with self.subTest(path.name):
                        self.assertIn("host_network.handlers()", line)


@unittest.skipUnless(can_separate(), "needs root and network namespaces")
class SeparateNetworkTests(unittest.TestCase):
    """The panel in a network without any connection, the service outside of it: what happens on a NAS."""

    def run_apart(self, url: str, **environment: str) -> dict:
        script = textwrap.dedent("""
            import json, sys
            from app.services import host_network
            from app.services.integration_engine.diagnosis import diagnose
            from app.services.integration_engine.manager import IntegrationManager
            item = {"instance_id": None, "provider_id": "emby", "name": "Emby", "base_url": sys.argv[1], "credentials": {"api_key": sys.argv[2]}, "settings": {"timeout_seconds": 3}}
            found = diagnose(sys.argv[1], lambda: IntegrationManager.read(item, strict=True))
            print(json.dumps({"state": host_network.state(), "ok": found["ok"], "code": found.get("error_code"), "route": found["route"], "version": found["version"], "partial": found["partial"]}))
        """)
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "1" / "ns").mkdir(parents=True)
            os.symlink(f"/proc/{os.getpid()}/ns/net", Path(folder) / "1" / "ns" / "net")
            done = subprocess.run(["unshare", "-n", sys.executable, "-c", script, url, KEY], cwd=ROOT, capture_output=True, text=True, timeout=60, check=False,
                                  env={**os.environ, "QNAP_HOST_PROC_ROOT": folder, **environment})
        self.assertEqual(done.returncode, 0, done.stderr[-800:])
        return json.loads(done.stdout.strip().splitlines()[-1])

    def test_a_service_out_of_reach_is_read_from_the_nas(self):
        address = lan_address()
        with Emby(host="0.0.0.0") as server:
            url = f"http://{address}:{server.port}"
            before = self.run_apart(url, QNAP_HOST_NETWORK="false")
            after = self.run_apart(url)
        self.assertEqual((before["ok"], before["code"], before["state"]), (False, "NO_ROUTE", "off"))
        self.assertEqual(after, {"state": "ready", "ok": True, "code": None, "route": "nas", "version": "4.9.1.80", "partial": []})

    def test_lucky_notices_and_proxies_take_the_same_way(self):
        script = textwrap.dedent("""
            import sys, urllib.request
            from app.services import host_network
            url = sys.argv[1]
            print(urllib.request.build_opener(*host_network.handlers()).open(url + "/System/Info/Public", timeout=4).status)
            print(urllib.request.build_opener(urllib.request.ProxyHandler({"http": url}), *host_network.handlers()).open("http://example.invalid/ping", timeout=4).status)
        """)
        with Emby(host="0.0.0.0", status=204) as server, tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "1" / "ns").mkdir(parents=True)
            os.symlink(f"/proc/{os.getpid()}/ns/net", Path(folder) / "1" / "ns" / "net")
            done = subprocess.run(["unshare", "-n", sys.executable, "-c", script, f"http://{lan_address()}:{server.port}"], cwd=ROOT, capture_output=True, text=True, timeout=60, check=False,
                                  env={**os.environ, "QNAP_HOST_PROC_ROOT": folder})
        self.assertEqual(done.stdout.split(), ["204", "204"], done.stderr[-600:])

    def test_loopback_stays_the_panels_own(self):
        with Emby() as server:
            self.assertFalse(self.run_apart(server.url)["ok"], "a service only for the NAS itself is not opened to the panel")


if __name__ == "__main__":
    unittest.main()
