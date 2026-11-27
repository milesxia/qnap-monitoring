from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

ANSI_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")
CONTROL_RE = re.compile(r"[^\x09\x0A\x0D\x20-\x7E\u0080-\uFFFF]")
MAX_LOG_LINES = 500
MAX_LOG_LINE_CHARS = 4096


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and value >= 0:
        return float(value)
    return None


def _nested(data: Any, *keys: str) -> Any:
    current = data
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def parse_container_stats(payload: dict[str, Any]) -> dict[str, Any]:
    """Normalize one Docker stats sample; unavailable values remain None."""
    cpu = payload.get("cpu_stats") if isinstance(payload.get("cpu_stats"), dict) else {}
    precpu = payload.get("precpu_stats") if isinstance(payload.get("precpu_stats"), dict) else {}
    cpu_usage = cpu.get("cpu_usage") if isinstance(cpu.get("cpu_usage"), dict) else {}
    prev_usage = precpu.get("cpu_usage") if isinstance(precpu.get("cpu_usage"), dict) else {}
    total = _number(cpu_usage.get("total_usage"))
    previous = _number(prev_usage.get("total_usage"))
    system = _number(cpu.get("system_cpu_usage"))
    previous_system = _number(precpu.get("system_cpu_usage"))
    online = _number(cpu.get("online_cpus"))
    per_cpu = cpu_usage.get("percpu_usage")
    if not online and isinstance(per_cpu, list):
        online = float(len(per_cpu)) if per_cpu else None
    cpu_percent = None
    if total is not None and previous is not None and system is not None and previous_system is not None:
        cpu_delta = total - previous
        system_delta = system - previous_system
        if cpu_delta >= 0 and system_delta > 0:
            cpu_percent = round((cpu_delta / system_delta) * (online or 1.0) * 100.0, 2)

    memory = payload.get("memory_stats") if isinstance(payload.get("memory_stats"), dict) else {}
    memory_usage = _number(memory.get("usage"))
    memory_limit = _number(memory.get("limit"))
    memory_stats = memory.get("stats") if isinstance(memory.get("stats"), dict) else {}
    inactive = _number(memory_stats.get("inactive_file"))
    if inactive is None:
        inactive = _number(memory_stats.get("total_inactive_file"))
    working_set = max(0.0, memory_usage - (inactive or 0.0)) if memory_usage is not None else None
    memory_percent = None
    if working_set is not None and memory_limit and memory_limit > 0:
        memory_percent = round(working_set / memory_limit * 100.0, 2)

    networks = payload.get("networks") if isinstance(payload.get("networks"), dict) else {}
    rx_values: list[float] = []
    tx_values: list[float] = []
    for item in networks.values():
        if not isinstance(item, dict):
            continue
        rx = _number(item.get("rx_bytes"))
        tx = _number(item.get("tx_bytes"))
        if rx is not None:
            rx_values.append(rx)
        if tx is not None:
            tx_values.append(tx)

    blkio = payload.get("blkio_stats") if isinstance(payload.get("blkio_stats"), dict) else {}
    io_entries = blkio.get("io_service_bytes_recursive")
    read_bytes = 0.0
    write_bytes = 0.0
    has_read = has_write = False
    if isinstance(io_entries, list):
        for entry in io_entries:
            if not isinstance(entry, dict):
                continue
            op = str(entry.get("op", "")).lower()
            value = _number(entry.get("value"))
            if value is None:
                continue
            if op == "read":
                read_bytes += value
                has_read = True
            elif op == "write":
                write_bytes += value
                has_write = True

    pids = _number(_nested(payload, "pids_stats", "current"))
    return {
        "sampled_at": datetime.now(timezone.utc).isoformat(),
        "cpu": {"percent": cpu_percent, "online_cpus": int(online) if online else None, "available": cpu_percent is not None},
        "memory": {
            "usage_bytes": int(memory_usage) if memory_usage is not None else None,
            "working_set_bytes": int(working_set) if working_set is not None else None,
            "limit_bytes": int(memory_limit) if memory_limit is not None else None,
            "percent": memory_percent,
            "available": working_set is not None,
        },
        "network": {
            "rx_bytes": int(sum(rx_values)) if rx_values else None,
            "tx_bytes": int(sum(tx_values)) if tx_values else None,
            "interfaces": len(networks),
            "available": bool(rx_values or tx_values),
        },
        "block_io": {
            "read_bytes": int(read_bytes) if has_read else None,
            "write_bytes": int(write_bytes) if has_write else None,
            "available": has_read or has_write,
        },
        "pids": {"current": int(pids) if pids is not None else None, "available": pids is not None},
    }


def decode_docker_log_stream(data: bytes, *, max_lines: int = MAX_LOG_LINES) -> dict[str, Any]:
    """Decode Docker's multiplexed stdout/stderr frames or a TTY plain stream."""
    streams: dict[str, list[str]] = {"stdout": [], "stderr": []}
    offset = 0
    framed = bool(data) and len(data) >= 8 and data[0] in (1, 2) and data[1:4] == b"\x00\x00\x00"
    if framed:
        while offset + 8 <= len(data):
            stream_type = data[offset]
            if stream_type not in (1, 2) or data[offset + 1:offset + 4] != b"\x00\x00\x00":
                framed = False
                break
            size = int.from_bytes(data[offset + 4:offset + 8], "big")
            offset += 8
            if size < 0 or offset + size > len(data):
                framed = False
                break
            chunk = data[offset:offset + size]
            offset += size
            name = "stdout" if stream_type == 1 else "stderr"
            streams[name].append(chunk.decode("utf-8", errors="replace"))
        if offset != len(data):
            framed = False
    if not framed:
        streams = {"stdout": [data.decode("utf-8", errors="replace")], "stderr": []}
    cleaned: dict[str, list[str]] = {}
    truncated = False
    for name, chunks in streams.items():
        text = ANSI_RE.sub("", "".join(chunks)).replace("\x00", "")
        text = CONTROL_RE.sub("", text)
        lines = text.splitlines()
        if len(lines) > max_lines:
            lines = lines[-max_lines:]
            truncated = True
        bounded = []
        for line in lines:
            if len(line) > MAX_LOG_LINE_CHARS:
                line = line[:MAX_LOG_LINE_CHARS]
                truncated = True
            bounded.append(line)
        cleaned[name] = bounded
    return {
        "stdout": cleaned["stdout"],
        "stderr": cleaned["stderr"],
        "lines": [{"stream": stream, "text": line} for stream in ("stdout", "stderr") for line in cleaned[stream]],
        "truncated": truncated,
    }
