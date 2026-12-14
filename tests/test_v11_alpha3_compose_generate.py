"""Generating a Compose file from a container started with docker run."""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

from app.services.compose_editor import validate_compose_yaml
from app.services.compose_generate import ComposeGenerateError, generate, service_name

CID = "0123456789ab" + "c" * 52
ANON = "f" * 64

IMAGE = {"Config": {
    "Env": ["PATH=/usr/local/bin:/usr/bin", "LANG=C.UTF-8"],
    "Cmd": ["/init"], "Entrypoint": None, "WorkingDir": "/app", "User": "",
    "Labels": {"org.opencontainers.image.title": "jellyfin"},
}}

INSPECT = {
    "Id": CID,
    "Name": "/Jellyfin",
    "Config": {
        "Image": "jellyfin/jellyfin:10.9",
        "Hostname": "0123456789ab",
        "Env": ["PATH=/usr/local/bin:/usr/bin", "LANG=C.UTF-8", "TZ=Asia/Shanghai", "JELLYFIN_PublishedServerUrl=http://nas:8096"],
        "Cmd": ["/init"], "Entrypoint": None, "WorkingDir": "/app", "User": "",
        "Labels": {"org.opencontainers.image.title": "jellyfin", "my.label": "kept"},
    },
    "HostConfig": {
        "NetworkMode": "bridge",
        "PortBindings": {"8096/tcp": [{"HostIp": "", "HostPort": "8096"}], "1900/udp": [{"HostIp": "", "HostPort": "1900"}]},
        "RestartPolicy": {"Name": "unless-stopped", "MaximumRetryCount": 0},
        "Devices": [{"PathOnHost": "/dev/dri", "PathInContainer": "/dev/dri", "CgroupPermissions": "rwm"}],
        "ShmSize": 67108864, "Memory": 0, "NanoCpus": 0,
        "LogConfig": {"Type": "json-file", "Config": {}},
    },
    "Mounts": [
        {"Type": "bind", "Source": "/share/Container/jellyfin/config", "Destination": "/config", "RW": True},
        {"Type": "bind", "Source": "/share/Multimedia", "Destination": "/media", "RW": False},
        {"Type": "volume", "Name": ANON, "Destination": "/cache", "RW": True},
    ],
}


class GenerateTests(unittest.TestCase):
    def setUp(self):
        self.result = generate(INSPECT, IMAGE)
        self.document = yaml.safe_load(self.result["yaml"])
        self.service = self.document["services"]["jellyfin"]

    def test_keeps_what_was_set_and_drops_image_defaults(self):
        self.assertEqual(self.service["image"], "jellyfin/jellyfin:10.9")
        self.assertEqual(self.service["container_name"], "Jellyfin")
        self.assertEqual(self.service["restart"], "unless-stopped")
        self.assertEqual(self.service["network_mode"], "bridge")
        self.assertEqual(self.service["ports"], ["1900:1900/udp", "8096:8096"])
        self.assertEqual(self.service["environment"], ["TZ=Asia/Shanghai", "JELLYFIN_PublishedServerUrl=http://nas:8096"])
        self.assertEqual(self.service["labels"], {"my.label": "kept"})
        self.assertEqual(self.service["devices"], ["/dev/dri:/dev/dri:rwm"])
        for absent in ("command", "working_dir", "hostname", "shm_size", "logging", "user"):
            self.assertNotIn(absent, self.service)

    def test_data_stays_where_it_was(self):
        self.assertEqual(self.service["volumes"], [
            "/share/Container/jellyfin/config:/config", "/share/Multimedia:/media:ro", f"{ANON}:/cache",
        ])
        # The anonymous volume is reused by name, not recreated empty.
        self.assertEqual(self.document["volumes"], {ANON: {"external": True}})

    def test_valid_compose(self):
        self.assertEqual(validate_compose_yaml(self.result["yaml"])["services"], ["jellyfin"])
        docker = shutil.which("docker")
        if not docker or subprocess.run([docker, "compose", "version"], capture_output=True).returncode != 0:
            self.skipTest("docker compose is not installed here")
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "docker-compose.yml").write_text(self.result["yaml"])
            check = subprocess.run([docker, "compose", "-f", "docker-compose.yml", "config", "--quiet"], cwd=folder, capture_output=True, text=True)
            self.assertEqual(check.returncode, 0, check.stderr)

    def test_custom_networks_are_external_with_fixed_addresses(self):
        inspect = {**INSPECT, "HostConfig": {**INSPECT["HostConfig"], "NetworkMode": "media"},
                   "NetworkSettings": {"Networks": {"media": {"IPAMConfig": {"IPv4Address": "172.30.0.5"}}, "proxy": {}}}}
        document = yaml.safe_load(generate(inspect, IMAGE)["yaml"])
        self.assertEqual(document["services"]["jellyfin"]["networks"], {"media": {"ipv4_address": "172.30.0.5"}, "proxy": None})
        self.assertEqual(document["networks"], {"media": {"external": True}, "proxy": {"external": True}})

    def test_refuses_what_cannot_be_reproduced(self):
        with self.assertRaises(ComposeGenerateError):
            generate({**INSPECT, "HostConfig": {**INSPECT["HostConfig"], "NetworkMode": "container:abc"}}, IMAGE)
        with self.assertRaises(ComposeGenerateError):
            generate({**INSPECT, "Config": {**INSPECT["Config"], "Labels": {"com.docker.compose.project": "x"}}}, IMAGE)

    def test_service_names(self):
        self.assertEqual(service_name("/My App.1"), "my-app-1")
        self.assertEqual(service_name("_x"), "x")


if __name__ == "__main__":
    unittest.main()
