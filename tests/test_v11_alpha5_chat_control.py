"""Telegram buttons and commands, and the WeCom app callback."""
from __future__ import annotations

import asyncio
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import notifications as notifications_api
from app.services.chat_control import ChatControl
from app.services.notification_manager import NotificationManager
from app.services.telegram_bot import TelegramBots, keyboard
from app.services.wecom_app import WeComCrypto, WeComError, tag
from app.storage.app_db import AppDB

RUN = "a" * 64
STOP = "b" * 64
SAFE = "c" * 64
TOKEN = "123456:abcdefghijklmnopqrstuvwxyz"
AES = "abcdefghijklmnopqrstuvwxyz0123456789ABCDEFG"
CORP = "ww0123456789abcdef"


class FakeEngine:
    enabled = True
    mutations_enabled = True

    def __init__(self):
        self.calls = []

    def list_containers(self, limit=100):
        return {"items": [
            {"id": RUN, "names": ["/jellyfin"], "state": "running", "status": "Up 2 hours"},
            {"id": STOP, "names": ["/old-app"], "state": "exited", "status": "Exited (0)"},
            {"id": SAFE, "names": ["/vault"], "state": "running", "status": "Up"},
            {"id": "d" * 64, "names": ["/qnap-monitoring"], "state": "running", "status": "Up"},
        ]}

    def restart_container(self, container_id):
        self.calls.append(("restart", container_id))
        return {"ok": True}

    def start_container(self, container_id):
        self.calls.append(("start", container_id))
        return {"ok": True}

    def container_logs(self, container_id, tail, timestamps):
        return {"lines": [{"text": f"line {index}"} for index in range(30)]}


class FakeCollectors:
    async def summary(self):
        return {"device": {"hostname": "nas", "model": "TS-673A"}, "cpu_percent": 12.3, "memory_percent": 40,
                "memory_used_bytes": 4 << 30, "memory_total_bytes": 16 << 30, "storage_used_percent": 55,
                "storage_free_bytes": 2 << 40, "cpu_temperature": 51, "uptime_seconds": 90000}


def make_app(tmp):
    db = AppDB(Path(tmp) / "app.db", "lite", "admin", "initial-pass-123")
    db.set_setting("protected_containers", '["vault"]')
    state = SimpleNamespace(app_db=db, docker_engine=FakeEngine(), collectors=FakeCollectors())
    return SimpleNamespace(state=state)


def run(coro):
    return asyncio.run(coro)


class ChatControlTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = make_app(self.tmp.name)
        self.control = ChatControl(self.app)

    def tearDown(self):
        self.tmp.cleanup()

    def test_status_list_detail_and_logs(self):
        status = run(self.control.handle_text("/status", "chat", "tg", False)).text
        self.assertIn("CPU：12%", status)
        self.assertIn("容器：1 个运行中，共 2 个", status, "protected and the panel's own container are not counted")
        listing = run(self.control.handle_text("容器", "chat", "tg", False))
        self.assertNotIn("vault", listing.text)
        self.assertNotIn("qnap-monitoring", listing.text)
        self.assertEqual([row[0][1] for row in listing.buttons], [f"c:{RUN[:12]}", f"c:{STOP[:12]}"])
        detail = run(self.control.handle_button(f"c:{RUN[:12]}", "chat", "tg", False))
        self.assertEqual([data for _, data in detail.buttons[0]], [f"a:restart:{RUN[:12]}", f"a:stop:{RUN[:12]}", f"l:{RUN[:12]}"])
        stopped = run(self.control.handle_button(f"c:{STOP[:12]}", "chat", "tg", False))
        self.assertEqual(stopped.buttons[0][0][1], f"a:start:{STOP[:12]}")
        logs = run(self.control.handle_text("日志 jelly", "chat", "tg", False)).text
        self.assertIn("line 29", logs)
        self.assertNotIn("line 14\n", logs)
        self.assertIn("没有找到", run(self.control.handle_text("日志 vault", "chat", "tg", False)).text)

    def test_actions_need_the_switch_confirmation_and_are_single_use(self):
        refused = run(self.control.handle_text("重启 jellyfin", "chat", "tg", False)).text
        self.assertIn("没有开启容器操作", refused)
        asked = run(self.control.handle_button(f"a:restart:{RUN[:12]}", "chat", "tg:alice", True))
        nonce = asked.buttons[0][0][1].split(":", 1)[1]
        self.assertIn("过期", run(self.control.handle_button(f"y:{nonce}", "other-chat", "tg:bob", True)).text, "other chats cannot confirm")
        asked = run(self.control.handle_button(f"a:restart:{RUN[:12]}", "chat", "tg:alice", True))
        nonce = asked.buttons[0][0][1].split(":", 1)[1]
        done = run(self.control.handle_button(f"y:{nonce}", "chat", "tg:alice", True)).text
        self.assertIn("已重启“jellyfin”", done)
        self.assertEqual(self.app.state.docker_engine.calls, [("restart", RUN)])
        self.assertIn("过期", run(self.control.handle_button(f"y:{nonce}", "chat", "tg:alice", True)).text)
        # Text confirmation, for WeCom.
        run(self.control.handle_text("启动 old-app", "wecom:alice", "wecom:alice", True))
        self.assertIn("已启动", run(self.control.handle_text("确认", "wecom:alice", "wecom:alice", True)).text)
        self.assertIn("过期", run(self.control.handle_text("确认", "wecom:alice", "wecom:alice", True)).text)
        # Expired confirmations do nothing.
        asked = run(self.control.handle_button(f"a:restart:{RUN[:12]}", "chat", "tg:alice", True))
        nonce = asked.buttons[0][0][1].split(":", 1)[1]
        with mock.patch("app.services.chat_control.time.time", return_value=time.time() + 200):
            self.assertIn("过期", run(self.control.handle_button(f"y:{nonce}", "chat", "tg:alice", True)).text)
        self.app.state.docker_engine.mutations_enabled = False
        self.assertIn("写操作", run(self.control.handle_text("重启 jellyfin", "chat", "tg", True)).text)
        with self.app.state.app_db._connect() as conn:
            actions = [row[0] for row in conn.execute("SELECT action FROM audit_logs WHERE action LIKE 'chat.%'")]
        self.assertEqual(actions, ["chat.container.restart", "chat.container.start"])

    def test_vault_cannot_be_touched_by_id(self):
        self.assertIn("没有找到", run(self.control.handle_button(f"a:restart:{SAFE[:12]}", "chat", "tg", True)).text)


class TelegramTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = make_app(self.tmp.name)
        self.bots = TelegramBots(self.app, lambda: None)
        self.sent = []
        self.bots._call = lambda config, method, body, timeout=10: self.sent.append((method, body)) or []
        self.config = {"bot_token": TOKEN, "chat_id": "-100123", "interactive": True, "allow_actions": False, "allowed_chat_ids": []}

    def tearDown(self):
        self.tmp.cleanup()

    def test_only_allowed_chats_are_answered(self):
        state = {}
        run(self.bots.handle({"message": {"chat": {"id": 999}, "text": "/status"}}, self.config, state))
        self.assertEqual((self.sent, state["ignored"]), ([], 1))
        run(self.bots.handle({"message": {"chat": {"id": -100123}, "from": {"username": "miles"}, "text": "/containers"}}, self.config, state))
        method, body = self.sent[-1]
        self.assertEqual((method, body["chat_id"]), ("sendMessage", "-100123"))
        self.assertIn("inline_keyboard", body["reply_markup"])

    def test_buttons_are_acknowledged(self):
        run(self.bots.handle({"callback_query": {"id": "q1", "data": f"c:{RUN[:12]}", "from": {"id": 7},
                                                 "message": {"chat": {"id": -100123}}}}, self.config))
        self.assertEqual([method for method, _ in self.sent], ["answerCallbackQuery", "sendMessage"])

    def test_backlog_is_skipped_on_start(self):
        calls = []

        def fake(config, method, body, timeout=10):
            calls.append(body)
            if len(calls) == 1:
                return [{"update_id": 41, "message": {"chat": {"id": -100123}, "text": "重启 jellyfin"}}]
            raise asyncio.CancelledError()

        self.bots._call = fake

        async def go():
            with self.assertRaises(asyncio.CancelledError):
                await self.bots._poll("ch", self.config)
        run(go())
        self.assertEqual(calls[0]["offset"], -1)
        self.assertEqual(calls[1]["offset"], 42, "the old command was not run")

    def test_keyboard_drops_oversized_data(self):
        from app.services.chat_control import Reply
        self.assertIsNone(keyboard(Reply("x", [[("a", "c:" + "名" * 30)]])))

    def test_config_and_alert_buttons(self):
        clean = NotificationManager.validate_channel("telegram", "x", {"bot_token": TOKEN, "chat_id": "-100123", "interactive": "true",
                                                                        "allowed_chat_ids": "-100123, 42"})
        self.assertEqual((clean["interactive"], clean["allow_actions"], clean["allowed_chat_ids"]), (True, False, ["-100123", "42"]))
        with self.assertRaises(ValueError):
            NotificationManager.validate_channel("telegram", "x", {"bot_token": TOKEN, "chat_id": "@mychannel", "interactive": True})
        with self.assertRaises(ValueError):
            NotificationManager.validate_channel("telegram", "x", {"bot_token": TOKEN, "chat_id": "1", "allowed_chat_ids": "abc"})
        markup = NotificationManager._buttons("telegram", clean, {"container": "jellyfin"})
        self.assertEqual(markup["inline_keyboard"][0][0]["callback_data"], "c:jellyfin")
        self.assertIsNone(NotificationManager._buttons("telegram", {**clean, "interactive": False}, {"container": "jellyfin"}))


class WeComTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        path = Path(self.tmp.name)
        self.db = AppDB(path / "app.db", "lite", "admin", "initial-pass-123")
        self.manager = NotificationManager(path / "app.db", path)
        self.manager.ensure_worker = lambda: None
        self.channel = self.manager.save_channel("wecom_app", "企业微信应用", {
            "corp_id": CORP, "agent_id": "1000002", "secret": "s" * 43, "token": "Tok123", "encoding_aes_key": AES,
            "allowed_users": "alice, bob", "allow_actions": "true"})
        app = FastAPI()
        app.state.notification_manager = self.manager
        app.state.app_db = self.db
        app.state.docker_engine = FakeEngine()
        app.state.collectors = FakeCollectors()
        app.include_router(notifications_api.router)
        self.client = TestClient(app)
        self.crypto = WeComCrypto("Tok123", AES, CORP)
        self.url = f"/api/notifications/wecom/{self.channel}/callback"

    def tearDown(self):
        self.client.close()
        self.tmp.cleanup()

    def post(self, sender, content, msg_id, timestamp=None, signature=None):
        timestamp = timestamp or str(int(time.time()))
        inner = (f"<xml><ToUserName><![CDATA[{CORP}]]></ToUserName><FromUserName><![CDATA[{sender}]]></FromUserName>"
                 f"<CreateTime>{timestamp}</CreateTime><MsgType><![CDATA[text]]></MsgType><Content><![CDATA[{content}]]></Content>"
                 f"<MsgId>{msg_id}</MsgId><AgentID>1000002</AgentID></xml>")
        encrypted = self.crypto.encrypt(inner)
        signature = signature or self.crypto.signature(timestamp, "n1", encrypted)
        body = f"<xml><ToUserName><![CDATA[{CORP}]]></ToUserName><Encrypt><![CDATA[{encrypted}]]></Encrypt><AgentID>1000002</AgentID></xml>"
        return self.client.post(self.url, params={"msg_signature": signature, "timestamp": timestamp, "nonce": "n1"}, content=body.encode())

    def answer(self, response):
        encrypted = tag(response.text, "Encrypt")
        self.crypto.verify(tag(response.text, "MsgSignature"), tag(response.text, "TimeStamp"), tag(response.text, "Nonce"), encrypted)
        return tag(self.crypto.decrypt(encrypted), "Content")

    def test_crypto_round_trip_and_checks(self):
        sealed = self.crypto.encrypt("你好")
        self.assertEqual(self.crypto.decrypt(sealed), "你好")
        with self.assertRaises(WeComError):
            WeComCrypto("Tok123", AES, "wwsomeoneelse").decrypt(sealed)
        with self.assertRaises(WeComError):
            self.crypto.verify("0" * 40, "1", "2", sealed)

    def test_url_check(self):
        timestamp, echo = str(int(time.time())), self.crypto.encrypt("echo-12345")
        response = self.client.get(self.url, params={"msg_signature": self.crypto.signature(timestamp, "n", echo), "timestamp": timestamp, "nonce": "n", "echostr": echo})
        self.assertEqual((response.status_code, response.text), (200, "echo-12345"))
        self.assertEqual(self.client.get(self.url, params={"msg_signature": "bad", "timestamp": timestamp, "nonce": "n", "echostr": echo}).status_code, 403)
        self.assertEqual(self.client.get("/api/notifications/wecom/nope/callback").status_code, 404)

    def test_commands_replays_and_strangers(self):
        response = self.post("alice", "状态", "1001")
        self.assertEqual(response.status_code, 200)
        self.assertIn("CPU：12%", self.answer(response))
        self.assertEqual(self.post("alice", "状态", "1001").text, "success", "a retried message is handled once")
        self.assertEqual(self.post("mallory", "容器", "1002").text, "success", "people not on the list get nothing")
        self.assertEqual(self.post("alice", "状态", "1003", signature="0" * 40).status_code, 403)
        self.assertEqual(self.post("alice", "状态", "1004", timestamp=str(int(time.time()) - 3600)).status_code, 403)
        self.assertIn("确定要重启", self.answer(self.post("bob", "重启 jellyfin", "1005")))
        self.assertIn("已重启", self.answer(self.post("bob", "确认", "1006")))

    def test_config_rules(self):
        clean = NotificationManager.validate_channel("wecom_app", "x", {"corp_id": CORP, "agent_id": "1000002", "secret": "s" * 43})
        self.assertEqual((clean["to_user"], clean["allowed_users"], clean["allow_actions"]), ("@all", [], False))
        self.assertNotIn("token", clean)
        for bad in ({"agent_id": "x"}, {"token": "Tok123"}, {"token": "Tok123", "encoding_aes_key": "short"}, {"to_user": "a b"}):
            with self.assertRaises(ValueError):
                NotificationManager.validate_channel("wecom_app", "x", {"corp_id": CORP, "agent_id": "1000002", "secret": "s" * 43, **bad})
        public = NotificationManager.public_config("wecom_app", self.manager.decrypt(self.manager.store.channel_secret(self.channel)))
        self.assertNotIn("secret", public)
        self.assertNotIn("encoding_aes_key", public)
        self.assertTrue(public["has_token"])


if __name__ == "__main__":
    unittest.main()
