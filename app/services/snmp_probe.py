"""A minimal SNMPv2c GET, used only to tell whether the NAS answers SNMP queries.

The collectors read temperatures and fans through SNMP (the metrics exporter,
NAS_IP and SNMP_COMMUNITY). This probe asks the same agent for sysDescr so the
panel can explain why those readings are missing. A wrong community string is
silently dropped by the agent, so it looks exactly like SNMP being disabled.
"""
from __future__ import annotations

import secrets
import socket

SYS_DESCR = "1.3.6.1.2.1.1.1.0"


def _length(value: int) -> bytes:
    if value < 0x80:
        return bytes([value])
    raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(raw)]) + raw


def _tlv(tag: int, body: bytes) -> bytes:
    return bytes([tag]) + _length(len(body)) + body


def _integer(value: int) -> bytes:
    return _tlv(0x02, value.to_bytes(max(1, (value.bit_length() + 8) // 8), "big", signed=True))


def _oid(text: str) -> bytes:
    parts = [int(part) for part in text.split(".")]
    body = bytes([parts[0] * 40 + parts[1]])
    for part in parts[2:]:
        chunk = [part & 0x7F]
        part >>= 7
        while part:
            chunk.append(0x80 | (part & 0x7F))
            part >>= 7
        body += bytes(reversed(chunk))
    return _tlv(0x06, body)


def build_get(community: str, oid: str | tuple[str, ...], request_id: int) -> bytes:
    oids = (oid,) if isinstance(oid, str) else oid
    varbinds = b"".join(_tlv(0x30, _oid(item) + b"\x05\x00") for item in oids)
    pdu = _tlv(0xA0, _integer(request_id) + _integer(0) + _integer(0) + _tlv(0x30, varbinds))
    return _tlv(0x30, _integer(1) + _tlv(0x04, community.encode()) + pdu)


def _read(data: bytes, index: int):
    tag = data[index]
    length = data[index + 1]
    index += 2
    if length & 0x80:
        size = length & 0x7F
        length = int.from_bytes(data[index:index + size], "big")
        index += size
    if index + length > len(data):
        raise ValueError("truncated SNMP message")
    return tag, data[index:index + length], index + length


def _varbinds(data: bytes, request_id: int):
    """(error, [(value_tag, value), ...]) in the order that was asked for."""
    tag, message, _ = _read(data, 0)
    if tag != 0x30:
        raise ValueError("not an SNMP message")
    _, _, index = _read(message, 0)          # version
    _, _, index = _read(message, index)      # community
    tag, pdu, _ = _read(message, index)
    if tag != 0xA2:
        raise ValueError("not a GetResponse")
    _, rid, index = _read(pdu, 0)
    if int.from_bytes(rid, "big", signed=True) != request_id:
        raise ValueError("request id mismatch")
    _, error, index = _read(pdu, index)
    _, _, index = _read(pdu, index)          # error index
    _, varbinds, _ = _read(pdu, index)
    values, position = [], 0
    while position < len(varbinds):
        _, varbind, position = _read(varbinds, position)
        _, _, index = _read(varbind, 0)      # oid
        value_tag, value, _ = _read(varbind, index)
        values.append((value_tag, value))
    return int.from_bytes(error, "big"), values


def parse_response(data: bytes, request_id: int):
    error, values = _varbinds(data, request_id)
    if not values:
        raise ValueError("empty SNMP answer")
    return error, *values[0]


def _value(tag: int, raw: bytes):
    if tag == 0x04:
        return raw.decode("utf-8", "replace").strip()
    if tag == 0x02:
        return int.from_bytes(raw, "big", signed=True)
    if tag in (0x41, 0x42, 0x43, 0x46):      # Counter32, Gauge32, TimeTicks, Counter64
        return int.from_bytes(raw, "big")
    return None                              # noSuchObject and friends


def get_values(host: str, community: str, oids: tuple[str, ...], *, port: int = 161, timeout: float = 3.0) -> dict:
    """One GET for a few values; {} when the agent does not answer. A missing value is None."""
    request_id = secrets.randbelow(2 ** 31 - 2) + 1
    try:
        family, socktype, proto, _, address = socket.getaddrinfo(host, port, type=socket.SOCK_DGRAM)[0]
        with socket.socket(family, socktype, proto) as sock:
            sock.settimeout(timeout)
            sock.connect(address)
            sock.send(build_get(community, tuple(oids), request_id))
            error, values = _varbinds(sock.recv(65535), request_id)
    except (OSError, ValueError, IndexError):
        return {}
    if error or len(values) != len(oids):
        return {}
    return {oid: _value(*item) for oid, item in zip(oids, values)}


def probe(host: str, community: str, *, port: int = 161, timeout: float = 2.0, attempts: int = 2) -> dict:
    host = str(host or "").strip()
    if not host:
        return {"ok": False, "code": "not_configured"}
    try:
        family, socktype, proto, _, address = socket.getaddrinfo(host, port, type=socket.SOCK_DGRAM)[0]
    except OSError:
        return {"ok": False, "code": "dns_failed"}
    for _ in range(max(1, attempts)):
        request_id = secrets.randbelow(2 ** 31 - 2) + 1
        with socket.socket(family, socktype, proto) as sock:
            sock.settimeout(timeout)
            try:
                sock.connect(address)
                sock.send(build_get(community, SYS_DESCR, request_id))
                data = sock.recv(8192)
            except (socket.timeout, TimeoutError):
                continue
            except ConnectionRefusedError:
                return {"ok": False, "code": "refused"}
            except OSError:
                return {"ok": False, "code": "network_error"}
        try:
            error, value_tag, value = parse_response(data, request_id)
        except (ValueError, IndexError):
            return {"ok": False, "code": "invalid_response"}
        if error:
            return {"ok": False, "code": "snmp_error"}
        text = value.decode("utf-8", "replace")[:200] if value_tag == 0x04 else ""
        return {"ok": True, "code": "ok", "system": text}
    return {"ok": False, "code": "timeout"}
