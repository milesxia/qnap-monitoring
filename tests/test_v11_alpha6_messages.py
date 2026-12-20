"""alpha.6: what the user reads when something is off (EVALUATION.md B2, B3, B4)."""
from __future__ import annotations

import socket
import subprocess
import unittest
import urllib.error
from pathlib import Path

from app.collectors.manager import CollectorStatus, CollectorTarget, describe_collector_error

ROOT = Path(__file__).resolve().parents[1]
TARGET = CollectorTarget("qnap", "http://127.0.0.1:9273/metrics", 10, 6.0)


class CollectorErrorTests(unittest.TestCase):
    def test_each_failure_reads_as_a_sentence(self):
        cases = [
            (urllib.error.URLError(ConnectionRefusedError(111, "Connection refused")), "采集程序没有运行（端口 9273 拒绝连接）。"),
            (urllib.error.URLError(socket.timeout("timed out")), "采集程序没有在 6 秒内响应。"),
            (TimeoutError("timed out"), "采集程序没有在 6 秒内响应。"),
            (urllib.error.HTTPError(TARGET.url, 500, "err", {}, None), "采集程序返回了 HTTP 500。"),
            (subprocess.TimeoutExpired(["sh"], 8), "采集脚本运行超时。"),
            (subprocess.CalledProcessError(2, ["sh"]), "采集脚本出错（退出码 2）。"),
            (ValueError("bad line"), "采集程序返回的数据无法解析。"),
            (RuntimeError("qnap-host-memory.sh returned no usable memory metrics"), "采集脚本没有返回可用的数据。"),
            (OSError("no route"), "无法连接采集程序。"),
            (KeyError("x"), "采集失败。"),
        ]
        for exc, expected in cases:
            self.assertEqual(describe_collector_error(exc, TARGET), expected, repr(exc))
        self.assertEqual(describe_collector_error(urllib.error.URLError(ConnectionRefusedError())), "采集程序没有运行（连接被拒绝）。")

    def test_status_keeps_the_raw_error_for_the_hover_text(self):
        state = CollectorStatus()
        state.failed(urllib.error.URLError(ConnectionRefusedError(111, "Connection refused")), TARGET)
        self.assertFalse(state.ok)
        self.assertEqual(state.last_error, "采集程序没有运行（端口 9273 拒绝连接）。")
        self.assertIn("Connection refused", state.last_error_detail)
        state.succeeded()
        self.assertEqual((state.ok, state.last_error, state.last_error_detail), (True, "", ""))
        app_vue = (ROOT / "frontend/src/App.vue").read_text(encoding="utf-8")
        self.assertEqual(app_vue.count(':title="state.last_error_detail || state.last_error"'), 3)
        self.assertNotIn(':title="state.last_error"', app_vue)


class DockerDisabledTests(unittest.TestCase):
    def test_docker_page_explains_once(self):
        page = (ROOT / "frontend/src/admin/pages/DockerPage.vue").read_text(encoding="utf-8")
        self.assertIn("failure.code === 'docker_engine_disabled'", page)
        self.assertIn("[key]: disabled ? '' : failure.message", page)
        # No "no containers yet" style empty state while Docker is switched off.
        for marker in ("loaded.containers && !containers.length", "loaded.images && !images.length",
                       "loaded.networks && !lists.networks.length", "loaded.volumes && !lists.volumes.length"):
            for line in [line for line in page.splitlines() if marker in line]:
                self.assertIn("!dockerOff", line, line[:120])


class IntegrationValidationTests(unittest.TestCase):
    def test_unknown_provider_is_still_refused(self):
        import tempfile
        from app.services.integration_engine.manager import IntegrationManager
        with tempfile.TemporaryDirectory() as tmp:
            manager = IntegrationManager(tmp)
            with self.assertRaises(ValueError):
                manager._validate_instance("no_such_provider", "x", "http://192.0.2.1", {}, {}, 60)


if __name__ == "__main__":
    unittest.main()


class PhoneAndFrameTests(unittest.TestCase):
    def test_phone_tap_targets(self):
        css = (ROOT / "frontend/src/admin/admin.css").read_text(encoding="utf-8")
        self.assertIn(".admin-button, .admin-button.small, .admin-segmented button, .wb-tabs button { min-height: 40px; }", css)
        switch = (ROOT / "frontend/src/components/LanguageSwitch.vue").read_text(encoding="utf-8")
        self.assertIn("@media (max-width: 760px) { .lang-switch button { min-height: 40px; } }", switch)

    def test_blank_settings_frame_offers_the_home_page(self):
        page = (ROOT / "frontend/src/admin/pages/HomeSettingsPage.vue").read_text(encoding="utf-8")
        self.assertIn('href="/?open=settings"', page)
        self.assertIn("contentDocument", page)
        app_vue = (ROOT / "frontend/src/App.vue").read_text(encoding="utf-8")
        self.assertIn("get('open') === 'settings'", app_vue)
        self.assertEqual(app_vue.count("if (embedSettings || (openSettingsOnLoad && !data.user?.display)) openSettings('appearance')"), 2)
