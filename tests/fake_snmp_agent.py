"""A small SNMP v2c agent for tests, written independently of the exporter's codec.

It answers GET, GETNEXT and GETBULK from a table of OID -> (type, value) with
the QNAP OIDs the panel reads, so the exporter's SNMP client can be exercised
over real UDP.
"""
from __future__ import annotations

import socket
import threading

INTEGER, OCTETS, NULL, OID, COUNTER32, GAUGE32, TICKS, COUNTER64 = 0x02, 0x04, 0x05, 0x06, 0x41, 0x42, 0x43, 0x46
NO_SUCH_OBJECT, END_OF_MIB = 0x80, 0x82


def enc_len(n):
    if n < 128:
        return bytes([n])
    body = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(body)]) + body


def tlv(tag, body):
    return bytes([tag]) + enc_len(len(body)) + body


def enc_int(value, tag=INTEGER):
    size = 1
    while not -(1 << (8 * size - 1)) <= value < (1 << (8 * size - 1)):
        size += 1
    return tlv(tag, value.to_bytes(size, "big", signed=True))


def enc_uint(value, tag):
    body = value.to_bytes(max(1, (value.bit_length() + 7) // 8), "big")
    if body[0] & 0x80:
        body = b"\x00" + body
    return tlv(tag, body)


def enc_oid(text):
    nums = [int(x) for x in text.split(".")]
    out = bytearray([40 * nums[0] + nums[1]])
    for n in nums[2:]:
        groups = []
        while True:
            groups.insert(0, n & 0x7F)
            n >>= 7
            if not n:
                break
        out += bytes([g | 0x80 for g in groups[:-1]] + [groups[-1]])
    return tlv(OID, bytes(out))


def dec(data, i):
    tag = data[i]
    n = data[i + 1]
    i += 2
    if n & 0x80:
        k = n & 0x7F
        n = int.from_bytes(data[i:i + k], "big")
        i += k
    return tag, data[i:i + n], i + n


def dec_oid(body):
    nums = [body[0] // 40, body[0] % 40]
    acc = 0
    for b in body[1:]:
        acc = acc * 128 + (b & 0x7F)
        if b < 0x80:
            nums.append(acc)
            acc = 0
    return ".".join(map(str, nums))


def key(oid):
    return tuple(int(x) for x in oid.split("."))


QNAP = {
    "1.3.6.1.4.1.24681.1.3.5.0": (INTEGER, 47),
    "1.3.6.1.4.1.24681.1.3.6.0": (INTEGER, 39),
}
for row, (desc, temp, status, model, capacity) in enumerate(
        (("HDD1", 36, "GOOD", "WDC WD40EFRX-68N32N0", 4000787030016),
         ("HDD2", 38, "GOOD", "ST4000VN008, \"NAS\"=x", 4000787030016)), start=1):
    base = "1.3.6.1.4.1.24681.1.3.11.1"
    QNAP[f"{base}.1.{row}"] = (INTEGER, row)
    QNAP[f"{base}.2.{row}"] = (OCTETS, desc)
    QNAP[f"{base}.3.{row}"] = (INTEGER, temp)
    QNAP[f"{base}.4.{row}"] = (OCTETS, status)
    QNAP[f"{base}.5.{row}"] = (OCTETS, model)
    QNAP[f"{base}.6.{row}"] = (COUNTER64, capacity)
for row, (name, rpm) in enumerate((("System FAN 1", 980), ("System FAN 2", 1012)), start=1):
    base = "1.3.6.1.4.1.24681.1.3.15.1"
    QNAP[f"{base}.1.{row}"] = (INTEGER, row)
    QNAP[f"{base}.2.{row}"] = (OCTETS, name)
    QNAP[f"{base}.3.{row}"] = (INTEGER, rpm)
QNAP["1.3.6.1.4.1.24681.1.3.16.0"] = (TICKS, 12345)  # something after the tables


class FakeAgent:
    def __init__(self, data=None, community="public", host="127.0.0.1", port=0):
        self.data = dict(QNAP if data is None else data)
        self.community = community
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind((host, port))
        self.port = self.sock.getsockname()[1]
        self.requests = []
        self.drop_next = 0  # simulate lost packets
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.stopped = False

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stopped = True
        self.sock.close()

    def value(self, oid):
        tag, value = self.data[oid]
        if tag == INTEGER:
            return enc_int(value)
        if tag == OCTETS:
            return tlv(OCTETS, value.encode() if isinstance(value, str) else value)
        return enc_uint(value, tag)

    def sorted_oids(self):
        return sorted(self.data, key=key)

    def next_after(self, oid):
        for candidate in self.sorted_oids():
            if key(candidate) > key(oid):
                return candidate
        return None

    def serve(self):
        while not self.stopped:
            try:
                packet, addr = self.sock.recvfrom(65535)
            except OSError:
                return
            if self.drop_next:
                self.drop_next -= 1
                continue
            _, msg, _ = dec(packet, 0)
            _, version, i = dec(msg, 0)
            _, community, i = dec(msg, i)
            pdu_tag, pdu, _ = dec(msg, i)
            if community.decode() != self.community:
                continue
            _, rid, j = dec(pdu, 0)
            _, a, j = dec(pdu, j)
            _, b, j = dec(pdu, j)
            _, binds, _ = dec(pdu, j)
            oids, k = [], 0
            while k < len(binds):
                _, vb, k = dec(binds, k)
                _, raw, _ = dec(vb, 0)
                oids.append(dec_oid(raw))
            self.requests.append((pdu_tag, oids))
            out = []
            if pdu_tag == 0xA0:
                for oid in oids:
                    out.append(enc_oid(oid) + (self.value(oid) if oid in self.data else tlv(NO_SUCH_OBJECT, b"")))
            elif pdu_tag in (0xA1, 0xA5):
                repetitions = int.from_bytes(b, "big") if pdu_tag == 0xA5 else 1
                current = oids[0]
                for _ in range(max(1, repetitions)):
                    nxt = self.next_after(current)
                    if nxt is None:
                        out.append(enc_oid(current) + tlv(END_OF_MIB, b""))
                        break
                    out.append(enc_oid(nxt) + self.value(nxt))
                    current = nxt
            body = tlv(0x30, b"".join(tlv(0x30, item) for item in out))
            pdu_out = tlv(0xA2, tlv(INTEGER, rid) + enc_int(0) + enc_int(0) + body)
            reply = tlv(0x30, tlv(INTEGER, version) + tlv(OCTETS, community) + pdu_out)
            try:
                self.sock.sendto(reply, addr)
            except OSError:
                return
