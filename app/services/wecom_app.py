"""WeCom self-built app: sending through the app API and the encrypted callback
that lets members send commands (status, containers, logs, actions).

The callback follows WeCom's message encryption: a SHA-1 signature over the
token, timestamp, nonce and ciphertext, and AES-256-CBC with the
EncodingAESKey, PKCS#7 padded to 32 bytes, wrapping
random(16) + length(4, big-endian) + message + CorpID.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import socket
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

API = "https://qyapi.weixin.qq.com/cgi-bin"
MAX_BODY = 64 * 1024
REPLAY_WINDOW = 600
_TAG = {}


class WeComError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def tag(xml: str, name: str) -> str | None:
    """The text of one element, CDATA or plain. WeCom's XML is flat and small."""
    pattern = _TAG.get(name)
    if pattern is None:
        pattern = _TAG[name] = re.compile(rf"<{name}>\s*(?:<!\[CDATA\[(.*?)\]\]>|([^<]*))\s*</{name}>", re.S)
    match = pattern.search(xml or "")
    if not match:
        return None
    return match.group(1) if match.group(1) is not None else match.group(2)


def _cdata(text: str) -> str:
    return "<![CDATA[" + str(text).replace("]]>", "]]]]><![CDATA[>") + "]]>"


class WeComCrypto:
    def __init__(self, token: str, encoding_aes_key: str, receive_id: str):
        self.token = token
        self.key = base64.b64decode(encoding_aes_key + "=")
        if len(self.key) != 32:
            raise WeComError("invalid_aes_key")
        self.receive_id = receive_id

    def signature(self, timestamp: str, nonce: str, encrypted: str) -> str:
        return hashlib.sha1("".join(sorted([self.token, str(timestamp), str(nonce), encrypted])).encode()).hexdigest()

    def verify(self, signature: str, timestamp: str, nonce: str, encrypted: str) -> None:
        expected = self.signature(timestamp, nonce, encrypted)
        if not signature or not hmac_compare(expected, signature):
            raise WeComError("bad_signature")

    def decrypt(self, encrypted: str) -> str:
        try:
            data = base64.b64decode(encrypted, validate=True)
        except (ValueError, TypeError):
            raise WeComError("bad_ciphertext") from None
        if not data or len(data) % 16:
            raise WeComError("bad_ciphertext")
        decryptor = Cipher(algorithms.AES(self.key), modes.CBC(self.key[:16])).decryptor()
        plain = decryptor.update(data) + decryptor.finalize()
        pad = plain[-1]
        if not 1 <= pad <= 32:
            raise WeComError("bad_padding")
        plain = plain[:-pad]
        if len(plain) < 20:
            raise WeComError("bad_ciphertext")
        length = struct.unpack(">I", plain[16:20])[0]
        message, receive_id = plain[20:20 + length], plain[20 + length:]
        if receive_id.decode("utf-8", "replace") != self.receive_id:
            raise WeComError("wrong_receiver")
        return message.decode("utf-8")

    def encrypt(self, message: str) -> str:
        body = message.encode("utf-8")
        plain = os.urandom(16) + struct.pack(">I", len(body)) + body + self.receive_id.encode()
        pad = 32 - len(plain) % 32
        plain += bytes([pad]) * pad
        encryptor = Cipher(algorithms.AES(self.key), modes.CBC(self.key[:16])).encryptor()
        return base64.b64encode(encryptor.update(plain) + encryptor.finalize()).decode()

    def reply(self, text: str, to_user: str, from_user: str, nonce: str) -> str:
        timestamp = str(int(time.time()))
        inner = (f"<xml><ToUserName>{_cdata(to_user)}</ToUserName><FromUserName>{_cdata(from_user)}</FromUserName>"
                 f"<CreateTime>{timestamp}</CreateTime><MsgType><![CDATA[text]]></MsgType><Content>{_cdata(text)}</Content></xml>")
        encrypted = self.encrypt(inner)
        return (f"<xml><Encrypt>{_cdata(encrypted)}</Encrypt><MsgSignature>{_cdata(self.signature(timestamp, nonce, encrypted))}</MsgSignature>"
                f"<TimeStamp>{timestamp}</TimeStamp><Nonce>{_cdata(nonce)}</Nonce></xml>")


def hmac_compare(a: str, b: str) -> bool:
    import hmac
    return hmac.compare_digest(a.encode(), str(b).encode())


class ReplayGuard:
    """WeCom retries a message it got no answer for; each one is handled once."""

    def __init__(self, keep_seconds: int = REPLAY_WINDOW):
        self.keep = keep_seconds
        self._seen: dict[str, float] = {}
        self._lock = threading.Lock()

    def first_time(self, key: str) -> bool:
        now = time.time()
        with self._lock:
            for old in [item for item, at in self._seen.items() if now - at > self.keep]:
                del self._seen[old]
            if key in self._seen:
                return False
            self._seen[key] = now
            return True


_tokens: dict[str, tuple[str, float]] = {}
_tokens_lock = threading.Lock()


def _get_json(url: str, body: dict[str, Any] | None = None, timeout: float = 8) -> dict[str, Any]:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(65536)
    except urllib.error.HTTPError as exc:
        raise WeComError(f"http_{exc.code}") from None
    except (TimeoutError, socket.timeout):
        raise WeComError("timeout") from None
    except urllib.error.URLError:
        raise WeComError("network_error") from None
    try:
        return json.loads(raw or b"{}")
    except ValueError:
        raise WeComError("invalid_response") from None


def access_token(config: dict[str, Any]) -> str:
    key = hashlib.sha256(f"{config['corp_id']}:{config['secret']}".encode()).hexdigest()
    with _tokens_lock:
        cached = _tokens.get(key)
        if cached and cached[1] > time.time():
            return cached[0]
    query = urllib.parse.urlencode({"corpid": config["corp_id"], "corpsecret": config["secret"]})
    data = _get_json(f"{API}/gettoken?{query}")
    if data.get("errcode", 0) != 0 or not data.get("access_token"):
        raise WeComError("wecom_app_rejected")
    with _tokens_lock:
        _tokens[key] = (data["access_token"], time.time() + min(7000, int(data.get("expires_in", 7200)) - 200))
    return data["access_token"]


def send_text(config: dict[str, Any], text: str, to_user: str | None = None) -> None:
    token = access_token(config)
    body = {"touser": to_user or config.get("to_user") or "@all", "msgtype": "text", "agentid": int(config["agent_id"]),
            "text": {"content": text[:2000]}}
    data = _get_json(f"{API}/message/send?access_token={urllib.parse.quote(token)}", body)
    if data.get("errcode", 0) != 0:
        if data.get("errcode") in (40014, 42001):
            with _tokens_lock:
                _tokens.clear()
        raise WeComError("wecom_app_rejected")
