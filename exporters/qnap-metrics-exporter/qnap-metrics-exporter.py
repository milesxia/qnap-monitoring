#!/usr/bin/env python3
"""Runs the panel's Telegraf configurations without Telegraf.

The SNMP (9273), host (9274) and PCIe (9275) exporters used to be three
Telegraf processes, the largest part of the image. They only use a small part
of Telegraf: SNMP v2c reads of a few values and tables, running shell scripts
that print InfluxDB line protocol, and serving the result in the Prometheus
text format. This module reads the same configuration files and does exactly
that, following Telegraf's own rules so the panel sees the same metric names
and labels as before:

* metric name ``<measurement>_<field>`` (a field called ``value`` keeps the
  measurement name); tags and, as Telegraf's ``string_as_label`` default does,
  string fields become labels; booleans are dropped;
* every metric gets the agent ``host`` tag unless it already has one; SNMP
  metrics also get the agent address tag (``agent_host_tag``) and, for
  ``index_as_tag`` tables, the row index;
* a sample is identified by its tags; a newer one replaces it; with an
  ``expiration_interval`` samples not refreshed in time disappear.

``--once CONFIG`` gathers once and prints line protocol, like
``telegraf --once`` with a file output (used by the disk inventory refresh).
"""
from __future__ import annotations

import decimal
import math
import os
import random
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import tomllib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BIND = os.environ.get("QNAP_EXPORTER_BIND", "127.0.0.1")
CONFIGS = (
    os.environ.get("QNAP_SNMP_EXPORTER_CONFIG", "/etc/qnap-monitoring/qnap-exporter.conf"),
    os.environ.get("QNAP_HOST_EXPORTER_CONFIG", "/etc/telegraf/telegraf.conf"),
    os.environ.get("QNAP_PCIE_EXPORTER_CONFIG", "/etc/qnap-monitoring/qnap-pcie-exporter.conf"),
)
HELP = "Telegraf collected metric"


def log(message: str) -> None:
    print(f"qnap-metrics-exporter: {message}", file=sys.stderr, flush=True)


# ---------------------------------------------------------------- values ----
class UInt(int):
    """An unsigned field value (SNMP counters and gauges, line protocol ``u``)."""


class Metric:
    __slots__ = ("name", "tags", "fields", "time")

    def __init__(self, name: str, tags: dict, fields: dict, timestamp: int | None = None):
        self.name = name
        self.tags = dict(tags)
        self.fields = dict(fields)
        self.time = timestamp if timestamp is not None else time.time_ns()


# ---------------------------------------------------------- configuration ---
_ENV = re.compile(r"\$\{(\w+)(?::-([^}]*))?\}")


def parse_duration(value, default: float = 0.0) -> float:
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return float(value)
    total, text = 0.0, str(value).strip()
    if text in ("", "0"):
        return 0.0
    units = {"ns": 1e-9, "us": 1e-6, "µs": 1e-6, "ms": 1e-3, "s": 1.0, "m": 60.0, "h": 3600.0}
    parts = re.findall(r"(\d+(?:\.\d+)?)(ns|us|µs|ms|s|m|h)", text)
    if not parts or "".join(a + b for a, b in parts) != text:
        raise ValueError(f"invalid duration: {value!r}")
    for amount, unit in parts:
        total += float(amount) * units[unit]
    return total


def load_config(path: str, environ=None) -> dict:
    environ = os.environ if environ is None else environ
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    # Telegraf replaces ${VAR} (and ${VAR:-default}) before parsing; comments are left alone.
    # Values are escaped for the quoted strings they land in, so a community string
    # or host name with a quote or backslash cannot break the file.
    def value(match):
        raw = environ.get(match.group(1)) or (match.group(2) or "")
        return raw.replace("\\", "\\\\").replace('"', '\\"')

    lines = []
    for line in text.splitlines():
        lines.append(line if line.lstrip().startswith("#") else _ENV.sub(value, line))
    return tomllib.loads("\n".join(lines))


def agent_settings(config: dict) -> dict:
    agent = config.get("agent", {})
    hostname = "" if agent.get("omit_hostname") else (agent.get("hostname") or socket.gethostname())
    return {"interval": parse_duration(agent.get("interval"), 10.0), "hostname": hostname,
            "round_interval": bool(agent.get("round_interval", True))}


# ---------------------------------------------------------- line protocol ---
def _unescape(text: str) -> str:
    return re.sub(r"\\(.)", r"\1", text)


def _split(text: str, separators: str, start: int = 0, quotes: bool = False) -> tuple[str, int]:
    """Read up to an unescaped separator (outside quotes in the field set); returns (piece, index)."""
    i, quoted = start, False
    while i < len(text):
        char = text[i]
        if char == "\\" and i + 1 < len(text):
            i += 2
            continue
        if quotes and char == '"':
            quoted = not quoted
        elif not quoted and char in separators:
            break
        i += 1
    return text[start:i], i


def _field_value(raw: str):
    if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
        return re.sub(r'\\([\\"])', r"\1", raw[1:-1])
    if raw in ("t", "T", "true", "True", "TRUE"):
        return True
    if raw in ("f", "F", "false", "False", "FALSE"):
        return False
    if re.fullmatch(r"-?\d+i", raw):
        return int(raw[:-1])
    if re.fullmatch(r"\d+u", raw):
        return UInt(int(raw[:-1]))
    if re.fullmatch(r"-?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?", raw):
        return float(raw)
    raise ValueError(f"invalid field value {raw!r}")


def parse_line(line: str) -> Metric:
    name, i = _split(line, ", ")
    if not name:
        raise ValueError("missing measurement")
    tags = {}
    while i < len(line) and line[i] == ",":
        piece, i = _split(line, ", ", i + 1)
        key, end = _split(piece, "=")
        value = piece[end + 1:]
        if end >= len(piece) or not key or not value:
            raise ValueError(f"invalid tag {piece!r}")
        tags[_unescape(key)] = _unescape(value)
    if i >= len(line) or line[i] != " ":
        raise ValueError("missing fields")
    while i < len(line) and line[i] == " ":
        i += 1
    fields = {}
    while True:
        piece, i = _split(line, ", ", i, quotes=True)
        key, end = _split(piece, "=")
        raw = piece[end + 1:]
        if end >= len(piece) or not key:
            raise ValueError(f"invalid field {piece!r}")
        fields[_unescape(key)] = _field_value(raw)
        if i < len(line) and line[i] == ",":
            i += 1
            continue
        break
    stamp = None
    rest = line[i:].strip()
    if rest:
        if not re.fullmatch(r"-?\d+", rest):
            raise ValueError(f"invalid timestamp {rest!r}")
        stamp = int(rest)
    return Metric(_unescape(name), tags, fields, stamp)


def parse_lines(text: str) -> tuple[list[Metric], list[str]]:
    metrics, errors = [], []
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            metrics.append(parse_line(line))
        except ValueError as exc:
            errors.append(f"line {number}: {exc}")
    return metrics, errors


def _escape(text: str, chars: str) -> str:
    text = text.replace("\\", "\\\\")
    for char in chars:
        text = text.replace(char, "\\" + char)
    return text.replace("\n", "\\n")


def format_line(metric: Metric, sort_fields: bool = True) -> str:
    """Telegraf's influx serializer: sorted tags, unsigned written as integers."""
    head = _escape(metric.name, ", ")
    for key in sorted(metric.tags):
        if metric.tags[key] != "":
            head += f",{_escape(key, ', =')}={_escape(str(metric.tags[key]), ', =')}"
    parts = []
    for key in (sorted(metric.fields) if sort_fields else metric.fields):
        value = metric.fields[key]
        if isinstance(value, bool):
            text = "true" if value else "false"
        elif isinstance(value, int):
            text = f"{min(int(value), 2**63 - 1)}i"
        elif isinstance(value, float):
            if not math.isfinite(value):
                continue
            text = repr(value)
        else:
            text = '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'
        parts.append(f"{_escape(key, ', =')}={text}")
    if not parts:
        return ""
    return f"{head} {','.join(parts)} {metric.time}"


# ------------------------------------------------------------ prometheus ---
_METRIC_BAD = re.compile(r"[^a-zA-Z0-9_:]")
_LABEL_BAD = re.compile(r"[^a-zA-Z0-9_]")


def sanitize_metric(name: str) -> str:
    name = _METRIC_BAD.sub("_", name)
    return "_" + name if name[:1].isdigit() else name


def sanitize_label(name: str) -> str | None:
    name = _LABEL_BAD.sub("_", name)
    if name[:1].isdigit():
        name = "_" + name
    return None if not name or name.startswith("__") else name


def go_float(value: float) -> str:
    """Go's strconv.FormatFloat(v, 'g', -1, 64), as the Prometheus client writes values."""
    if value == 1:
        return "1"
    if value == 0:
        return "0"
    if value == -1:
        return "-1"
    if math.isnan(value):
        return "NaN"
    if math.isinf(value):
        return "+Inf" if value > 0 else "-Inf"
    sign, digits, exponent = decimal.Decimal(repr(float(value))).normalize().as_tuple()
    digits = "".join(map(str, digits))
    point = len(digits) + exponent  # position of the decimal point
    exp10 = point - 1
    prefix = "-" if sign else ""
    # Shortest 'g' switches to %e when the exponent is < -4 or >= 6 (Go's eprec for shortest).
    if exp10 < -4 or exp10 >= 6:
        mantissa = digits[0] + ("." + digits[1:] if len(digits) > 1 else "")
        return f"{prefix}{mantissa}e{'-' if exp10 < 0 else '+'}{abs(exp10):02d}"
    if point <= 0:
        return f"{prefix}0.{'0' * -point}{digits}"
    if point >= len(digits):
        return f"{prefix}{digits}{'0' * (point - len(digits))}"
    return f"{prefix}{digits[:point]}.{digits[point:]}"


def _label_value(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


class PrometheusOutput:
    """outputs.prometheus_client with metric_version 1 and string_as_label on."""

    def __init__(self, expiration: float = 0.0, clock=time.monotonic):
        self.expiration = expiration
        self.clock = clock
        self.lock = threading.Lock()
        self.families: dict[str, dict[tuple, tuple]] = {}

    def add(self, metrics: list[Metric]) -> None:
        now = self.clock()
        with self.lock:
            for metric in metrics:
                labels = {}
                for key, value in metric.tags.items():
                    name = sanitize_label(key)
                    if name:
                        labels[name] = value
                for key, value in metric.fields.items():
                    if isinstance(value, str):
                        name = sanitize_label(key)
                        if name:
                            labels[name] = value
                sample_id = tuple(sorted(metric.tags.items()))
                for key, value in metric.fields.items():
                    if isinstance(value, (bool, str)) or not isinstance(value, (int, float)):
                        continue
                    name = sanitize_metric(metric.name if key == "value" else f"{metric.name}_{key}")
                    self.families.setdefault(name, {})[sample_id] = (dict(labels), float(value), now + self.expiration)

    def render(self) -> bytes:
        now = self.clock()
        out = []
        with self.lock:
            for name in sorted(self.families):
                samples = self.families[name]
                if self.expiration > 0:
                    for key in [key for key, sample in samples.items() if sample[2] < now]:
                        del samples[key]
                if not samples:
                    continue
                out.append(f"# HELP {name} {HELP}")
                out.append(f"# TYPE {name} untyped")
                lines = []
                for labels, value, _ in samples.values():
                    body = ",".join(f'{key}="{_label_value(labels[key])}"' for key in sorted(labels))
                    lines.append(f"{name}{{{body}}} {go_float(value)}" if body else f"{name} {go_float(value)}")
                out.extend(sorted(lines))
        return ("\n".join(out) + "\n").encode("utf-8") if out else b""


# -------------------------------------------------------------- SNMP v2c ---
class SnmpError(Exception):
    pass


NO_SUCH = {0x80, 0x81, 0x82}


def _ber_length(length: int) -> bytes:
    if length < 0x80:
        return bytes([length])
    raw = length.to_bytes((length.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(raw)]) + raw


def _tlv(tag: int, payload: bytes) -> bytes:
    return bytes([tag]) + _ber_length(len(payload)) + payload


def _ber_int(value: int, tag: int = 0x02) -> bytes:
    length = max(1, (value.bit_length() + 8) // 8)
    return _tlv(tag, value.to_bytes(length, "big", signed=True))


def _ber_oid(oid: str) -> bytes:
    arcs = [int(part) for part in oid.strip(".").split(".")]
    if len(arcs) < 2:
        raise SnmpError(f"invalid OID {oid}")
    out = bytearray([arcs[0] * 40 + arcs[1]])
    for arc in arcs[2:]:
        chunk = [arc & 0x7F]
        arc >>= 7
        while arc:
            chunk.append(0x80 | (arc & 0x7F))
            arc >>= 7
        out.extend(reversed(chunk))
    return _tlv(0x06, bytes(out))


def _read_tlv(data: bytes, pos: int) -> tuple[int, bytes, int]:
    if pos + 2 > len(data):
        raise SnmpError("truncated response")
    tag, length = data[pos], data[pos + 1]
    pos += 2
    if length & 0x80:
        count = length & 0x7F
        if count == 0 or count > 4 or pos + count > len(data):
            raise SnmpError("bad length")
        length = int.from_bytes(data[pos:pos + count], "big")
        pos += count
    if pos + length > len(data):
        raise SnmpError("truncated response")
    return tag, data[pos:pos + length], pos + length


def _decode_oid(raw: bytes) -> str:
    if not raw:
        raise SnmpError("empty OID")
    arcs = [raw[0] // 40, raw[0] % 40] if raw[0] < 80 else [2, raw[0] - 80]
    value = 0
    for byte in raw[1:]:
        value = (value << 7) | (byte & 0x7F)
        if not byte & 0x80:
            arcs.append(value)
            value = 0
    return ".".join(map(str, arcs))


def _decode_value(tag: int, raw: bytes):
    if tag == 0x02:
        return int.from_bytes(raw, "big", signed=True) if raw else 0
    if tag == 0x04:
        return raw.decode("utf-8", "replace")
    if tag in (0x41, 0x42, 0x43, 0x46):  # Counter32, Gauge32, TimeTicks, Counter64
        return UInt(int.from_bytes(raw, "big", signed=False))
    if tag == 0x40 and len(raw) == 4:  # IpAddress
        return ".".join(str(byte) for byte in raw)
    if tag == 0x06:
        return "." + _decode_oid(raw)
    if tag == 0x05 or tag in NO_SUCH:
        return None
    return raw.hex()


def oid_key(oid: str) -> tuple[int, ...]:
    return tuple(int(part) for part in oid.strip(".").split("."))


class SnmpClient:
    def __init__(self, host: str, port: int = 161, community: str = "public", timeout: float = 5.0,
                 retries: int = 1, max_repetitions: int = 10):
        self.host, self.port, self.community = host, port, community
        self.timeout, self.retries, self.max_repetitions = timeout, retries, max_repetitions
        self._request_id = random.randint(1, 2**30)

    def _message(self, pdu_tag: int, request_id: int, a: int, b: int, oids: list[str]) -> bytes:
        binds = b"".join(_tlv(0x30, _ber_oid(oid) + b"\x05\x00") for oid in oids)
        pdu = _tlv(pdu_tag, _ber_int(request_id) + _ber_int(a) + _ber_int(b) + _tlv(0x30, binds))
        return _tlv(0x30, _ber_int(1) + _tlv(0x04, self.community.encode()) + pdu)

    def _parse(self, data: bytes, request_id: int):
        tag, body, _ = _read_tlv(data, 0)
        if tag != 0x30:
            raise SnmpError("not an SNMP message")
        _, _, pos = _read_tlv(body, 0)  # version
        _, _, pos = _read_tlv(body, pos)  # community
        tag, pdu, _ = _read_tlv(body, pos)
        if tag != 0xA2:
            raise SnmpError(f"unexpected PDU type {tag:#x}")
        _, raw_id, pos = _read_tlv(pdu, 0)
        if int.from_bytes(raw_id, "big", signed=True) != request_id:
            return None
        _, raw_status, pos = _read_tlv(pdu, pos)
        status = int.from_bytes(raw_status, "big", signed=True)
        _, _, pos = _read_tlv(pdu, pos)
        if status:
            raise SnmpError(f"agent returned error status {status}")
        _, binds, _ = _read_tlv(pdu, pos)
        result, pos = [], 0
        while pos < len(binds):
            _, bind, pos = _read_tlv(binds, pos)
            _, raw_oid, inner = _read_tlv(bind, 0)
            value_tag, raw_value, _ = _read_tlv(bind, inner)
            result.append((_decode_oid(raw_oid), value_tag, _decode_value(value_tag, raw_value)))
        return result

    def _request(self, pdu_tag: int, a: int, b: int, oids: list[str]):
        self._request_id = self._request_id % (2**31 - 1) + 1
        request_id = self._request_id
        message = self._message(pdu_tag, request_id, a, b, oids)
        last_error: Exception = SnmpError("no response")
        family = socket.AF_INET6 if ":" in self.host else socket.AF_INET
        for _ in range(self.retries + 1):
            with socket.socket(family, socket.SOCK_DGRAM) as sock:
                sock.settimeout(self.timeout)
                try:
                    sock.connect((self.host, self.port))
                    sock.send(message)
                    deadline = time.monotonic() + self.timeout
                    while True:
                        sock.settimeout(max(0.01, deadline - time.monotonic()))
                        parsed = self._parse(sock.recv(65535), request_id)
                        if parsed is not None:
                            return parsed
                except (socket.timeout, TimeoutError) as exc:
                    last_error = SnmpError(f"request timeout (after {self.retries} retries)")
                    last_error.__cause__ = exc
                except OSError as exc:
                    last_error = SnmpError(str(exc))
        raise last_error

    def get(self, oids: list[str]) -> dict[str, object]:
        values = {}
        for start in range(0, len(oids), 60):
            for oid, tag, value in self._request(0xA0, 0, 0, oids[start:start + 60]):
                if tag not in NO_SUCH and value is not None:
                    values[oid] = value
        return values

    def walk(self, root: str) -> list[tuple[str, object]]:
        """BulkWalk like gosnmp: GETBULK from the root until leaving its subtree."""
        root = root.strip(".")
        prefix = root + "."
        rows, current, seen = [], root, set()
        while True:
            binds = self._request(0xA5, 0, self.max_repetitions, [current])
            if not binds:
                return rows
            for oid, tag, value in binds:
                if tag == 0x82 or not oid.startswith(prefix) or oid in seen:
                    return rows
                if oid_key(oid) <= oid_key(current):
                    raise SnmpError("agent returned OIDs out of order")
                seen.add(oid)
                if tag not in NO_SUCH and value is not None:
                    rows.append((oid, value))
                current = oid


# ----------------------------------------------------------------- inputs ---
def parse_agent(address: str) -> tuple[str, int]:
    text = address.split("://", 1)[1] if "://" in address else address
    if text.startswith("["):
        host, _, rest = text[1:].partition("]")
        return host, int(rest.lstrip(":") or 161)
    if text.count(":") == 1:
        host, port = text.split(":")
        return host, int(port or 161)
    return text, 161


class SnmpInput:
    def __init__(self, config: dict, hostname: str):
        self.config = config
        self.hostname = hostname
        self.interval = parse_duration(config.get("interval"), 0.0)
        self.name_override = config.get("name_override")
        self.tag_name = config.get("agent_host_tag", "agent_host")
        if int(config.get("version", 2)) != 2:
            raise ValueError("only SNMP v2c is supported")
        self.agents = [parse_agent(item) for item in config.get("agents", ["udp://127.0.0.1:161"])]

    def client(self, host: str, port: int) -> SnmpClient:
        return SnmpClient(host, port, str(self.config.get("community", "public")),
                          parse_duration(self.config.get("timeout"), 5.0), int(self.config.get("retries", 3)),
                          int(self.config.get("max_repetitions", 10)))

    def _tags(self, host: str) -> dict:
        return {self.tag_name: host}

    def gather(self) -> tuple[list[Metric], list[str]]:
        metrics, errors = [], []
        for host, port in self.agents:
            client = self.client(host, port)
            try:
                metrics.extend(self._gather_agent(client, host))
            except (SnmpError, OSError) as exc:
                errors.append(f"agent {host}: {exc}")
        for metric in metrics:
            if self.hostname:
                metric.tags.setdefault("host", self.hostname)
        return metrics, errors

    def _gather_agent(self, client: SnmpClient, host: str) -> list[Metric]:
        metrics = []
        fields = self.config.get("field", [])
        if fields:
            values = client.get([str(item["oid"]).strip(".") for item in fields])
            tags, found = self._tags(host), {}
            for item in fields:
                value = values.get(str(item["oid"]).strip("."))
                if value is None:
                    continue
                if item.get("is_tag"):
                    tags[item["name"]] = value if isinstance(value, str) else str(int(value))
                else:
                    found[item["name"]] = value
            if found:
                metrics.append(Metric(self.name_override or self.config.get("name") or "snmp", tags, found))
        for table in self.config.get("table", []):
            rows: dict[str, tuple[dict, dict]] = {}
            order: list[str] = []
            for item in table.get("field", []):
                column = str(item["oid"]).strip(".")
                for oid, value in client.walk(column):
                    index = oid[len(column) + 1:]
                    if index not in rows:
                        rows[index] = ({}, {})
                        order.append(index)
                    if item.get("is_tag"):
                        rows[index][0][item["name"]] = value if isinstance(value, str) else str(int(value))
                    else:
                        rows[index][1][item["name"]] = value
            for index in order:
                row_tags, row_fields = rows[index]
                if not row_fields:
                    continue
                tags = self._tags(host)
                tags.update(row_tags)
                if table.get("index_as_tag"):
                    tags["index"] = index
                metrics.append(Metric(self.name_override or table.get("name") or "snmp", tags, row_fields))
        return metrics


class ExecInput:
    def __init__(self, config: dict, hostname: str):
        if config.get("data_format", "influx") != "influx":
            raise ValueError("only data_format = influx is supported")
        self.commands = [list(command) if isinstance(command, list) else ["/bin/sh", "-c", command]
                         for command in config.get("commands", [])]
        self.timeout = parse_duration(config.get("timeout"), 5.0)
        self.interval = parse_duration(config.get("interval"), 0.0)
        self.name_override = config.get("name_override")
        self.hostname = hostname

    def gather(self) -> tuple[list[Metric], list[str]]:
        metrics, errors = [], []
        for command in self.commands:
            try:
                process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                           encoding="utf-8", errors="replace", start_new_session=True)
            except OSError as exc:
                errors.append(f"{command[-1]}: {exc}")
                continue
            try:
                out, err = process.communicate(timeout=self.timeout)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except OSError:
                    pass
                process.communicate()
                errors.append(f"{command[-1]}: command timed out after {self.timeout:g}s")
                continue
            if process.returncode != 0:
                # Like Telegraf's exec input: a failed command contributes no metrics.
                detail = (err or "").strip().splitlines()[-1:] or [""]
                errors.append(f"{command[-1]}: exit status {process.returncode} {detail[0][:200]}".rstrip())
                continue
            parsed, problems = parse_lines(out)
            errors.extend(f"{command[-1]}: {problem}" for problem in problems)
            for metric in parsed:
                if self.name_override:
                    metric.name = self.name_override
                if self.hostname:
                    metric.tags.setdefault("host", self.hostname)
            metrics.extend(parsed)
        return metrics, errors


def build_inputs(config: dict) -> list:
    agent = agent_settings(config)
    inputs = []
    for kind, items in config.get("inputs", {}).items():
        factory = {"snmp": SnmpInput, "exec": ExecInput}.get(kind)
        if factory is None:
            raise ValueError(f"unsupported input plugin: {kind}")
        for item in items:
            plugin = factory(item, agent["hostname"])
            plugin.interval = plugin.interval or agent["interval"]
            inputs.append(plugin)
    return inputs


# ----------------------------------------------------------------- server ---
class Exporter:
    def __init__(self, path: str, environ=None):
        self.path = path
        config = load_config(path, environ)
        self.agent = agent_settings(config)
        self.inputs = build_inputs(config)
        outputs = config.get("outputs", {}).get("prometheus_client", [])
        if len(outputs) != 1:
            raise ValueError(f"{path}: exactly one prometheus_client output is required")
        listen = str(outputs[0].get("listen", ":9273"))
        self.port = int(listen.rsplit(":", 1)[1])
        self.metrics_path = outputs[0].get("path", "/metrics")
        self.output = PrometheusOutput(parse_duration(outputs[0].get("expiration_interval"), 60.0))
        self.last_errors: dict[int, str] = {}

    def collect(self, index: int) -> None:
        plugin = self.inputs[index]
        metrics, errors = plugin.gather()
        self.output.add(metrics)
        message = "; ".join(errors)
        if message and message != self.last_errors.get(index):
            log(f"{os.path.basename(self.path)} input {index + 1}: {message}")
        elif not message and self.last_errors.get(index):
            log(f"{os.path.basename(self.path)} input {index + 1}: working again")
        self.last_errors[index] = message

    def schedule(self, index: int) -> None:
        interval = max(1.0, self.inputs[index].interval)
        while True:
            try:
                self.collect(index)
            except Exception as exc:  # one bad round never stops the input
                log(f"{os.path.basename(self.path)} input {index + 1} failed: {type(exc).__name__}: {exc}")
            now = time.time()
            wait = interval - (now % interval) if self.agent["round_interval"] else interval
            time.sleep(max(0.5, wait))

    def handler(self):
        exporter = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path.split("?", 1)[0] != exporter.metrics_path:
                    self.send_error(404)
                    return
                body = exporter.output.render()
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        return Handler

    def start(self, bind: str = BIND) -> ThreadingHTTPServer:
        server = ThreadingHTTPServer((bind, self.port), self.handler())
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, name=f"metrics-{self.port}", daemon=True).start()
        for index in range(len(self.inputs)):
            threading.Thread(target=self.schedule, args=(index,), name=f"input-{self.port}-{index}", daemon=True).start()
        return server


def run_once(path: str, out=sys.stdout, environ=None) -> int:
    config = load_config(path, environ)
    sort_fields = any(item.get("influx_sort_fields") for item in config.get("outputs", {}).get("file", []))
    failed = False
    for plugin in build_inputs(config):
        metrics, errors = plugin.gather()
        for error in errors:
            log(error)
            failed = True
        for metric in metrics:
            line = format_line(metric, sort_fields)
            if line:
                out.write(line + "\n")
    out.flush()
    return 1 if failed else 0


def run_config(path: str, retry: float = 60.0) -> None:
    """Start one exporter; a broken file or a taken port only affects this one, and is retried."""
    last = ""
    while True:
        try:
            exporter = Exporter(path)
            exporter.start()
            log(f"{os.path.basename(path)}: {len(exporter.inputs)} input(s) on {BIND}:{exporter.port}")
            return
        except Exception as exc:
            message = f"{os.path.basename(path)} cannot start: {type(exc).__name__}: {exc}"
            if message != last:
                log(message + f" (retrying every {retry:g} s)")
                last = message
            time.sleep(retry)


def main() -> None:
    # The other exporters in this process keep running whatever happens here.
    for path in CONFIGS:
        threading.Thread(target=run_config, args=(path,), name=f"config-{os.path.basename(path)}", daemon=True).start()
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--once":
        sys.exit(run_once(sys.argv[2]))
    main()
