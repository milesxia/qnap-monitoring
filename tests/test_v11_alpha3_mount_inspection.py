import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.services import mount_inspection


class FakeEngine:
    enabled = True

    def __init__(self, mounts):
        self.mounts = mounts

    def inspect_container(self, ref):
        return {"id": "abcdef1234567890", "name": "qnap-monitoring", "mounts": self.mounts}


class FakeDiscovery:
    def __init__(self, projects):
        self.projects = projects

    def discover(self, engine=None, force=False):
        return {"projects": self.projects}


class MountInspectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "app1").mkdir()
        (self.root / "app1" / "docker-compose.yml").write_text("services: {}\n")
        self.env = mock.patch.dict(os.environ, {"HOSTNAME": "abcdef123456", "QNAP_MANAGEMENT_CONTAINER_NAME": "qnap-monitoring"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_reports_panel_mounts_and_project_status(self):
        engine = FakeEngine([
            {"Type": "bind", "Source": str(self.root), "Destination": str(self.root), "RW": True},
            {"Type": "bind", "Source": "/var/run/docker.sock", "Destination": "/var/run/docker.sock", "RW": True},
        ])
        missing = "/share/CACHEDEV1_DATA/.qpkg/container-station/data/application/web"
        discovery = FakeDiscovery([
            {"project_name": "app1", "directory": str(self.root / "app1"), "compose_files": [{"name": "docker-compose.yml"}], "containers": []},
            {"project_name": "web", "directory": missing, "compose_files": [], "containers": [{"config_files": f"{missing}/docker-compose.yml"}]},
        ])
        result = mount_inspection.inspect(engine, discovery)
        self.assertTrue(result["panel_container_found"])
        self.assertEqual({item["type"] for item in result["mounts"]}, {"bind", "socket"})
        by_name = {item["project_name"]: item for item in result["projects"]}
        self.assertEqual(by_name["app1"]["status"], "ok")
        self.assertIsNone(by_name["app1"]["fix"])
        self.assertEqual(by_name["app1"]["mount"]["destination"], str(self.root))
        self.assertEqual(by_name["web"]["status"], "not_mounted")
        parent = str(Path(missing).parent)
        self.assertEqual(by_name["web"]["fix"], f"- {parent}:{parent}")
        self.assertEqual(result["projects"][0]["project_name"], "web", "problems are listed first")
        self.assertEqual(result["summary"]["problems"], 1)

    def test_works_without_docker(self):
        result = mount_inspection.inspect(None, FakeDiscovery([]))
        self.assertFalse(result["panel_container_found"])
        self.assertEqual(result["mounts"], [])


if __name__ == "__main__":
    unittest.main()
