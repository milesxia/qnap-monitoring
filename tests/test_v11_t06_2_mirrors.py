from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.services.registry_mirrors import (
    BUILTIN_MIRRORS,
    RegistryMirrorCatalog,
    RegistryMirrorError,
    mirror_image_reference,
    split_dockerhub_reference,
    pull_via_mirror,
)


class FakeEngine:
    def __init__(self):
        self.pulls = []
        self.tags = []
        self.inspects = []

    def pull_image(self, reference, tag=None, on_progress=None):
        self.pulls.append((reference, tag))
        return {"layer_count": 2}

    def tag_image(self, source, repository, tag):
        self.tags.append((source, repository, tag))
        return {"tagged": True}

    def inspect_image(self, reference):
        self.inspects.append(reference)
        return {"id": "sha256:" + "a" * 64, "tags": [reference]}


class RegistryMirrorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.catalog = RegistryMirrorCatalog(Path(self.tmp.name) / "app.db")

    def tearDown(self):
        self.tmp.cleanup()

    def test_five_builtins_are_present_and_dockerhub_scoped(self):
        items = self.catalog.list()
        self.assertEqual(len([x for x in items if x["kind"] == "builtin"]), 5)
        self.assertTrue(all(x["scope"] == "Docker Hub" for x in items))

    def test_builtin_image_reference_normalization(self):
        self.assertEqual(split_dockerhub_reference("nginx:alpine"), ("library/nginx", "alpine"))
        self.assertEqual(split_dockerhub_reference("docker.io/acme/app:v2"), ("acme/app", "v2"))
        self.assertEqual(mirror_image_reference("nginx:latest", "https://docker.1ms.run")[0], "docker.1ms.run/library/nginx:latest")

    def test_non_dockerhub_registry_is_not_rewritten(self):
        with self.assertRaises(RegistryMirrorError) as ctx:
            mirror_image_reference("ghcr.io/acme/app:latest", "https://docker.1ms.run")
        self.assertEqual(ctx.exception.code, "mirror_registry_unsupported")

    def test_custom_mirror_is_persisted(self):
        item = self.catalog.add("Private mirror", "https://mirror.example.com")
        self.assertEqual(self.catalog.get(item["id"])["url"], "https://mirror.example.com")
        self.assertTrue(self.catalog.delete(item["id"]))

    def test_custom_mirror_rejects_http_and_local_hosts(self):
        for url in ("http://mirror.example.com", "https://127.0.0.1", "https://nas.local", "https://user:pass@mirror.example.com"):
            with self.subTest(url=url), self.assertRaises(RegistryMirrorError):
                self.catalog.add("bad", url)

    def test_builtin_cannot_be_deleted(self):
        with self.assertRaises(RegistryMirrorError):
            self.catalog.delete("1ms")

    def test_pull_via_mirror_retags_to_original_dockerhub_reference(self):
        engine = FakeEngine()
        result = pull_via_mirror(engine, "nginx:alpine", self.catalog.get("1ms"))
        self.assertEqual(engine.pulls, [("docker.1ms.run/library/nginx:alpine", None)])
        self.assertEqual(engine.tags, [("docker.1ms.run/library/nginx:alpine", "library/nginx", "alpine")])
        self.assertEqual(engine.inspects, ["library/nginx:alpine"])
        self.assertEqual(result["reference"], "library/nginx:alpine")
        self.assertEqual(result["mirror"]["id"], "1ms")

    def test_direct_pull_without_mirror_keeps_registry_path(self):
        engine = FakeEngine()
        result = pull_via_mirror(engine, "nginx:alpine", None)
        self.assertEqual(engine.pulls, [("nginx:alpine", None)])
        self.assertEqual(engine.inspects, ["nginx:alpine"])
        self.assertEqual(engine.tags, [])
        self.assertEqual(result["mirror"], None)

    def test_direct_mode_preserves_non_dockerhub_registry(self):
        engine = FakeEngine()
        result = pull_via_mirror(engine, "ghcr.io/acme/app:latest", None)
        self.assertEqual(engine.pulls, [("ghcr.io/acme/app:latest", None)])
        self.assertEqual(result["reference"], "ghcr.io/acme/app:latest")


if __name__ == "__main__":
    unittest.main()
