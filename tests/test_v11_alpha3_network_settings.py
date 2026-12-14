import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.services import outbound_proxy, registry_mirrors


class MemoryDB:
    def __init__(self):
        self.values = {}

    def get_setting(self, key, default=""):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = value


class FakeEngine:
    def __init__(self, fail_direct=False):
        self.fail_direct = fail_direct
        self.pulled = []

    def pull_image(self, reference, tag=None, on_progress=None):
        self.pulled.append(reference)
        if self.fail_direct and not reference.startswith("docker.1ms.run/"):
            raise RuntimeError("timeout")
        return {"status": "ok"}

    def tag_image(self, source, repository, tag):
        pass

    def inspect_image(self, reference):
        return {"id": "sha256:" + "a" * 64}


class NetworkSettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = MemoryDB()
        outbound_proxy.configure(self.db, Path(self.tmp.name))
        self.catalog = registry_mirrors.RegistryMirrorCatalog(Path(self.tmp.name) / "app.db")

    def tearDown(self):
        outbound_proxy.configure(None, Path(self.tmp.name))
        self.tmp.cleanup()

    def test_proxy_is_encrypted_and_masked(self):
        result = outbound_proxy.save(proxy_url="http://me:s3cret@10.0.0.2:7890", keep_proxy=False, scopes=["telegram"], mirror_mode="native", default_mirror_id="")
        self.assertEqual(result["proxy_url"], "http://me:***@10.0.0.2:7890")
        self.assertNotIn("s3cret", self.db.values[outbound_proxy.SETTING_KEY])
        self.assertEqual(outbound_proxy.proxy_for("telegram"), "http://me:s3cret@10.0.0.2:7890")
        self.assertEqual(outbound_proxy.proxy_for("update_check"), "", "scopes limit where the proxy applies")
        kept = outbound_proxy.save(proxy_url=None, keep_proxy=True, scopes=["telegram", "update_check"], mirror_mode="native", default_mirror_id="")
        self.assertTrue(kept["proxy_has_password"])
        self.assertEqual(outbound_proxy.proxy_for("update_check"), "http://me:s3cret@10.0.0.2:7890")

    def test_rejects_bad_proxy_and_mode_without_mirror(self):
        for bad in ("socks5://1.2.3.4:1080", "http://host:99999", "http://host/path"):
            with self.assertRaises(outbound_proxy.NetworkSettingsError):
                outbound_proxy.normalize_proxy_url(bad)
        with self.assertRaises(outbound_proxy.NetworkSettingsError):
            outbound_proxy.save(proxy_url="", keep_proxy=False, scopes=[], mirror_mode="force", default_mirror_id="")
        self.assertEqual(outbound_proxy.normalize_proxy_url("10.0.0.2:7890"), "http://10.0.0.2:7890")

    def test_mirror_modes(self):
        outbound_proxy.save(proxy_url="", keep_proxy=False, scopes=[], mirror_mode="native", default_mirror_id="")
        engine = FakeEngine(fail_direct=True)
        with self.assertRaises(RuntimeError):
            registry_mirrors.pull_with_policy(engine, self.catalog, "nginx:alpine", None)

        outbound_proxy.save(proxy_url="", keep_proxy=False, scopes=[], mirror_mode="fallback", default_mirror_id="1ms")
        engine = FakeEngine(fail_direct=True)
        result = registry_mirrors.pull_with_policy(engine, self.catalog, "nginx:alpine", None)
        self.assertTrue(result["fallback"])
        self.assertEqual(result["mirror"]["id"], "1ms")
        self.assertEqual(engine.pulled[0], "nginx:alpine")

        engine = FakeEngine(fail_direct=True)
        with self.assertRaises(RuntimeError, msg="non-Docker-Hub images never go through a mirror"):
            registry_mirrors.pull_with_policy(engine, self.catalog, "ghcr.io/owner/app:1", None)

        outbound_proxy.save(proxy_url="", keep_proxy=False, scopes=[], mirror_mode="force", default_mirror_id="1ms")
        engine = FakeEngine()
        result = registry_mirrors.pull_with_policy(engine, self.catalog, "nginx:alpine", None)
        self.assertEqual(result["mirror"]["id"], "1ms")
        self.assertTrue(engine.pulled[0].startswith("docker.1ms.run/"))

    def test_handler_uses_configured_proxy(self):
        outbound_proxy.save(proxy_url="http://10.0.0.2:7890", keep_proxy=False, scopes=["update_check"], mirror_mode="native", default_mirror_id="")
        handler = outbound_proxy.handler("update_check")
        self.assertEqual(handler.proxies.get("https"), "http://10.0.0.2:7890")
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertEqual(outbound_proxy.handler("telegram").proxies, {})


if __name__ == "__main__":
    unittest.main()
