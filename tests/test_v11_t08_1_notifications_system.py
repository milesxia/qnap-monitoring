"""Notification channels (DingTalk, Feishu, email, Telegram API base), system diagnostics and the SNMP probe."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import http.server
import json
import os
import socket
import sqlite3
import tempfile
import threading
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import auth as auth_api
from app.api import notifications as notifications_api
from app.api import system as system_api
from app.auth.login_guard import LoginGuard
from app.services import notification_manager as nm
from app.services import snmp_probe
from app.services.notification_manager import NotificationManager, NotificationSendError
from app.services.system_diagnostics import collect
from app.storage.app_db import AppDB
from app.storage.notification_store import NotificationStore

DINGTALK = "https://oapi.dingtalk.com/robot/send?access_token=abc123"
FEISHU = "https://open.feishu.cn/open-apis/bot/v2/hook/0a1b2c3d-4e5f-6789-abcd-ef0123456789"
TOKEN = "123456:abcdefghijklmnopqrstuvwxyz"


class QuietManager(NotificationManager):
    def ensure_worker(self):
        pass


class ChannelValidationTests(unittest.TestCase):
    validate = staticmethod(NotificationManager.validate_channel)

    def test_dingtalk_and_feishu_accept_only_official_hosts(self):
        self.assertEqual(self.validate("dingtalk", "x", {"webhook_url": DINGTALK})["webhook_url"], DINGTALK)
        self.assertIn("secret", self.validate("dingtalk", "x", {"webhook_url": DINGTALK, "secret": "SEC" + "a" * 40}))
        self.assertIn("webhook_url", self.validate("feishu", "x", {"webhook_url": FEISHU.replace("open.feishu.cn", "open.larksuite.com")}))
        for kind, bad in (("dingtalk", "https://evil.example/robot/send?access_token=a"),
                          ("dingtalk", DINGTALK.replace("https", "http")),
                          ("feishu", "https://open.feishu.cn/open-apis/other"),
                          ("feishu", "https://user:pw@open.feishu.cn/open-apis/bot/v2/hook/0a1b2c3d4e")):
            with self.assertRaises(ValueError):
                self.validate(kind, "x", {"webhook_url": bad})
        with self.assertRaises(ValueError):
            self.validate("dingtalk", "x", {"webhook_url": DINGTALK, "secret": "not-a-dingtalk-secret"})

    def test_email_rules(self):
        clean = self.validate("email", "x", {"smtp_host": "smtp.qq.com", "security": "ssl", "username": "me@qq.com",
                                             "password": "app-code", "from_addr": "me@qq.com", "to_addrs": "a@x.com, b@y.org"})
        self.assertEqual((clean["smtp_port"], clean["to_addrs"]), (465, ["a@x.com", "b@y.org"]))
        with self.assertRaises(ValueError) as caught:
            self.validate("email", "x", {"smtp_host": "smtp.lan", "security": "none", "username": "me", "password": "pw",
                                         "from_addr": "me@lan.local", "to_addrs": ["a@x.com"]})
        self.assertEqual(str(caught.exception), "smtp_plaintext_auth_refused")
        for bad in ({"to_addrs": ["a@x.com\r\nBcc: z@z.com"]}, {"from_addr": "nobody"}, {"to_addrs": []}):
            config = {"smtp_host": "smtp.qq.com", "from_addr": "me@qq.com", "to_addrs": ["a@x.com"], **bad}
            with self.assertRaises(ValueError):
                self.validate("email", "x", config)

    def test_telegram_api_base_must_be_https(self):
        self.assertNotIn("api_base", self.validate("telegram", "x", {"bot_token": TOKEN, "chat_id": "1", "api_base": "https://api.telegram.org/"}))
        self.assertEqual(self.validate("telegram", "x", {"bot_token": TOKEN, "chat_id": "1", "api_base": "https://tg.example.com/proxy"})["api_base"],
                         "https://tg.example.com/proxy")
        with self.assertRaises(ValueError):
            self.validate("telegram", "x", {"bot_token": TOKEN, "chat_id": "1", "api_base": "http://tg.example.com"})


class ManagerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.svc = QuietManager(Path(self.tmp.name) / "app.db", self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_secrets_are_hidden_and_kept_when_left_blank(self):
        channel_id = self.svc.save_channel("telegram", "ops", {"bot_token": TOKEN, "chat_id": "42"})
        view = self.svc.describe_channels()[0]["config"]
        self.assertEqual(view, {"chat_id": "42", "has_bot_token": True, "interactive": False, "allow_actions": False, "allowed_chat_ids": []})
        self.svc.save_channel("telegram", "ops", {"bot_token": "", "chat_id": "43"}, channel_id=channel_id)
        stored = self.svc.decrypt(self.svc.store.channel_secret(channel_id))
        self.assertEqual((stored["bot_token"], stored["chat_id"]), (TOKEN, "43"))
        with self.assertRaises(ValueError):
            self.svc.save_channel("telegram", "ops", {"chat_id": "1"}, channel_id="missing")

    def test_old_databases_are_migrated_without_losing_channels(self):
        path = Path(self.tmp.name) / "old.db"
        with sqlite3.connect(path) as db:
            db.execute("""CREATE TABLE notification_channels (channel_id TEXT PRIMARY KEY,
                kind TEXT NOT NULL CHECK(kind IN ('telegram','wecom')), name TEXT NOT NULL, config_encrypted TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL)""")
            db.execute("INSERT INTO notification_channels VALUES('c1','telegram','ops','enc',1,1,1)")
        store = NotificationStore(path)
        store.save_channel("c2", "email", "mail", "enc", True)
        self.assertEqual({row["channel_id"] for row in store.list_channels()}, {"c1", "c2"})
        NotificationStore(path)  # a second start must not rebuild or fail
        with self.assertRaises(sqlite3.IntegrityError):
            store.save_channel("c3", "carrier-pigeon", "x", "enc", True)

    def sent(self, kind, config):
        captured = {}
        with mock.patch.object(nm, "_post_json", side_effect=lambda k, url, body: captured.update(url=url, body=body)):
            asyncio.run(self.svc._send(kind, config, "hello"))
        return captured

    def test_dingtalk_signature_matches_the_documented_algorithm(self):
        secret = "SEC" + "b" * 40
        sent = self.sent("dingtalk", {"webhook_url": DINGTALK, "secret": secret})
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(sent["url"]).query)
        timestamp = query["timestamp"][0]
        expected = base64.b64encode(hmac.new(secret.encode(), f"{timestamp}\n{secret}".encode(), hashlib.sha256).digest()).decode()
        self.assertEqual(query["sign"][0], expected)
        self.assertEqual(sent["body"]["text"]["content"], "hello")

    def test_feishu_signature_matches_the_documented_algorithm(self):
        sent = self.sent("feishu", {"webhook_url": FEISHU, "secret": "abcdefgh123"})
        body = sent["body"]
        expected = base64.b64encode(hmac.new(f"{body['timestamp']}\nabcdefgh123".encode(), digestmod=hashlib.sha256).digest()).decode()
        self.assertEqual(body["sign"], expected)
        self.assertEqual(body["content"]["text"], "hello")

    def test_telegram_uses_the_configured_api_base(self):
        sent = self.sent("telegram", {"bot_token": TOKEN, "chat_id": "1", "api_base": "https://tg.example.com/p"})
        self.assertEqual(sent["url"], f"https://tg.example.com/p/bot{TOKEN}/sendMessage")

    def test_email_is_sent_over_ssl_and_auth_errors_have_a_code(self):
        import smtplib
        config = {"smtp_host": "smtp.qq.com", "smtp_port": 465, "security": "ssl", "username": "me@qq.com",
                  "password": "code", "from_addr": "me@qq.com", "to_addrs": ["a@x.com"]}
        with mock.patch("smtplib.SMTP_SSL") as smtp:
            asyncio.run(self.svc._send("email", config, "QNAP Monitoring · 容器异常停止\n容器：web"))
        client = smtp.return_value
        client.login.assert_called_once_with("me@qq.com", "code")
        mail = client.send_message.call_args.args[0]
        self.assertEqual(mail["Subject"], "QNAP Monitoring · 容器异常停止")
        with mock.patch("smtplib.SMTP_SSL") as smtp:
            smtp.return_value.login.side_effect = smtplib.SMTPAuthenticationError(535, b"no")
            with self.assertRaises(NotificationSendError) as caught:
                asyncio.run(self.svc._send("email", config, "x"))
        self.assertEqual(caught.exception.code, "smtp_auth_failed")

    def test_messages_use_readable_labels(self):
        message = NotificationManager._format_message("container.abnormal_stop", {"container": "web", "token": "x"})
        self.assertEqual(message, "QNAP Monitoring · 容器异常停止\n容器：web")


class ReplyServer:
    def __init__(self, status, payload):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                body = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/hook"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class PostJsonErrorTests(unittest.TestCase):
    def code_for(self, kind, status, payload):
        server = ReplyServer(status, payload)
        try:
            nm._post_json(kind, server.url, {})
        except NotificationSendError as exc:
            return exc.code
        finally:
            server.close()
        return "ok"

    def test_provider_replies_map_to_codes(self):
        self.assertEqual(self.code_for("dingtalk", 200, {"errcode": 0}), "ok")
        self.assertEqual(self.code_for("dingtalk", 200, {"errcode": 310000, "errmsg": "sign not match"}), "dingtalk_rejected")
        self.assertEqual(self.code_for("feishu", 200, {"code": 19021}), "feishu_rejected")
        self.assertEqual(self.code_for("feishu", 200, {"StatusCode": 0}), "ok")
        self.assertEqual(self.code_for("telegram", 401, {"ok": False}), "http_401")


class NotificationApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db = AppDB(Path(self.tmp.name) / "app.db", "lite", "admin", "initial-pass-123")
        db.set_password(1, "admin-pass-1234", must_change=False)
        viewer = db.create_user("viewer", "viewer-pass-123", "viewer")
        db.set_password(viewer["id"], "viewer-pass-123", must_change=False)
        app = FastAPI()
        app.state.app_db = db
        app.state.login_guard = LoginGuard()
        app.state.notification_manager = QuietManager(Path(self.tmp.name) / "app.db", self.tmp.name)
        for router in (auth_api.router, notifications_api.router, system_api.router):
            app.include_router(router)
        self.app = app

    def tearDown(self):
        self.tmp.cleanup()

    def client(self, username, password):
        client = TestClient(self.app)
        self.addCleanup(client.close)
        self.assertEqual(client.post("/api/auth/login", json={"username": username, "password": password}).status_code, 200)
        return client

    def test_admins_see_editable_config_viewers_do_not_and_nobody_sees_secrets(self):
        admin = self.client("admin", "admin-pass-1234")
        created = admin.post("/api/notifications/channels", json={"kind": "dingtalk", "name": "钉钉", "config": {"webhook_url": DINGTALK}})
        self.assertEqual(created.status_code, 200)
        listed = admin.get("/api/notifications/channels").json()["items"][0]
        self.assertEqual(listed["config"], {"has_webhook_url": True, "has_secret": False})
        self.assertNotIn("abc123", json.dumps(listed))
        viewer = self.client("viewer", "viewer-pass-123")
        self.assertNotIn("config", viewer.get("/api/notifications/channels").json()["items"][0])
        self.assertEqual(admin.get("/api/notifications/rules").json()["event_labels"]["agent.offline"], "Agent 离线")

    def test_failed_test_sends_report_the_reason(self):
        admin = self.client("admin", "admin-pass-1234")
        channel_id = admin.post("/api/notifications/channels", json={"kind": "telegram", "name": "tg",
                                                                     "config": {"bot_token": TOKEN, "chat_id": "1"}}).json()["channel_id"]
        with mock.patch.object(nm, "_post_json", side_effect=NotificationSendError("telegram_rejected")):
            response = admin.post(f"/api/notifications/channels/{channel_id}/test")
        self.assertEqual((response.status_code, response.json()["detail"]), (502, "telegram_rejected"))

    def test_diagnostics_need_an_operator(self):
        viewer = self.client("viewer", "viewer-pass-123")
        self.assertEqual(viewer.get("/api/system/diagnostics").status_code, 403)
        admin = self.client("admin", "admin-pass-1234")
        with mock.patch.dict(os.environ, {"NAS_IP": ""}):
            data = admin.get("/api/system/diagnostics").json()
        self.assertEqual(data["snmp"]["code"], "not_configured")
        self.assertEqual([item["path"] for item in data["mounts"]], ["/host-proc", "/host-sys", "/host-etc-config", "/share"])


class SnmpProbeTests(unittest.TestCase):
    def agent(self, reply):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", 0))

        def serve():
            data, peer = sock.recvfrom(4096)
            if reply:
                # Echo the request id back inside a GetResponse carrying sysDescr.
                _, message, _ = snmp_probe._read(data, 0)
                _, _, index = snmp_probe._read(message, 0)
                _, _, index = snmp_probe._read(message, index)
                _, pdu, _ = snmp_probe._read(message, index)
                _, rid, _ = snmp_probe._read(pdu, 0)
                request_id = int.from_bytes(rid, "big", signed=True)
                varbind = snmp_probe._tlv(0x30, snmp_probe._oid(snmp_probe.SYS_DESCR) + snmp_probe._tlv(0x04, b"QNAP TS-464"))
                pdu = snmp_probe._tlv(0xA2, snmp_probe._integer(request_id) + snmp_probe._integer(0) + snmp_probe._integer(0)
                                      + snmp_probe._tlv(0x30, varbind))
                sock.sendto(snmp_probe._tlv(0x30, snmp_probe._integer(1) + snmp_probe._tlv(0x04, b"public") + pdu), peer)
            sock.close()

        threading.Thread(target=serve, daemon=True).start()
        return sock.getsockname()[1]

    def test_a_responding_agent_reports_its_system(self):
        result = snmp_probe.probe("127.0.0.1", "public", port=self.agent(True), timeout=2)
        self.assertEqual((result["ok"], result["system"]), (True, "QNAP TS-464"))

    def test_silence_means_timeout_and_a_closed_port_means_refused(self):
        self.assertEqual(snmp_probe.probe("127.0.0.1", "wrong", port=self.agent(False), timeout=0.3, attempts=1)["code"], "timeout")
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        self.assertIn(snmp_probe.probe("127.0.0.1", "public", port=port, timeout=0.5, attempts=1)["code"], {"refused", "timeout"})

    def test_collect_without_nas_ip_reports_not_configured(self):
        with mock.patch.dict(os.environ, {"NAS_IP": ""}):
            self.assertEqual(collect()["snmp"]["code"], "not_configured")


if __name__ == "__main__":
    unittest.main()
