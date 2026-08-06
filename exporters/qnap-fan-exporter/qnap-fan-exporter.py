#!/usr/bin/env python3
import glob
import hashlib
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.request
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOSTNAME = os.environ.get("QNAP_HOSTNAME", "qnap")
PORT = int(os.environ.get("QNAP_FAN_EXPORTER_PORT", "9278"))
SYS_ROOT = os.environ.get("QNAP_FAN_SYS_ROOT", "/host-sys")
HOST_ROOT = os.environ.get("QNAP_FAN_HOST_ROOT", "/host-proc/1/root")
SNMP_URL = os.environ.get("QNAP_SNMP_METRICS_URL", "http://qnap-exporter:9273/metrics")
PCIE_URL = os.environ.get("QNAP_PCIE_METRICS_URL", "http://qnap-pcie-exporter:9275/metrics")
REFRESH_SECONDS = max(1.0, float(os.environ.get("QNAP_FAN_REFRESH_SECONDS", "2")))
HTTP_TIMEOUT = max(0.5, float(os.environ.get("QNAP_FAN_HTTP_TIMEOUT", "1.5")))
HAL_TIMEOUT = max(1.0, float(os.environ.get("QNAP_FAN_HAL_TIMEOUT", "3.0")))
HAL_MAX_INDEX = min(32, max(4, int(os.environ.get("QNAP_FAN_HAL_MAX_INDEX", "16"))))
HAL_REFRESH_SECONDS = max(60.0, float(os.environ.get("QNAP_FAN_HAL_REFRESH_SECONDS", "600")))

BDF_RE = re.compile(r"(?<![0-9a-fA-F])([0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7])(?![0-9a-fA-F])")
FAN_FILE_RE = re.compile(r"fan([0-9]+)_input")
HWMON_INDEX_RE = re.compile(r"/hwmon/hwmon[0-9]+/")
RPM_RE = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*rpm", re.IGNORECASE)
MODEL_CONFIG_CANDIDATES = [
    os.path.join(HOST_ROOT, "etc", "model.conf"),
    os.path.join(HOST_ROOT, "etc", "config", "model.conf"),
    os.path.join(HOST_ROOT, "etc", "default_config", "model.conf"),
    os.path.join(HOST_ROOT, "etc", "platform.conf"),
    os.path.join(HOST_ROOT, "etc", "config", "platform.conf"),
]

metrics_lock = threading.Lock()
metrics_payload = "# fan collector is starting\n"
last_success = 0.0
hal_cache_lock = threading.Lock()
hal_cache_value = None
hal_cache_time = 0.0


def read_text(path, default=""):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read().strip()
    except OSError:
        return default


def read_rpm(path):
    raw = read_text(path)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if value < 0 or value > 200000:
        return None
    return value


def prom_escape(value):
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def normalize(value):
    return re.sub(r"[^a-z0-9]+", "", str(value).lower())


def short_hash(value):
    return hashlib.sha1(value.encode("utf-8", errors="replace")).hexdigest()[:10]


def canonical_path(path):
    return HWMON_INDEX_RE.sub("/hwmon/", os.path.realpath(path))


def extract_bdf(path):
    matches = BDF_RE.findall(path)
    return matches[-1].lower() if matches else ""


def fan_number(value):
    match = re.search(r"([0-9]+)", str(value))
    return match.group(1) if match else ""


def fetch_text(url):
    request = urllib.request.Request(url, headers={"User-Agent": "qnap-fan-exporter/1.2"})
    with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
        return response.read().decode("utf-8", errors="replace")


def parse_labels(raw):
    labels = {}
    if not raw:
        return labels
    index = 0
    length = len(raw)
    while index < length:
        while index < length and raw[index] in " ,":
            index += 1
        start = index
        while index < length and raw[index] not in "=,":
            index += 1
        key = raw[start:index].strip()
        if not key or index >= length or raw[index] != "=":
            break
        index += 1
        if index >= length or raw[index] != '"':
            break
        index += 1
        value = []
        escaped = False
        while index < length:
            char = raw[index]
            index += 1
            if escaped:
                value.append({"n": "\n", "t": "\t", "r": "\r"}.get(char, char))
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                break
            else:
                value.append(char)
        labels[key] = "".join(value)
        while index < length and raw[index] != ",":
            index += 1
        if index < length:
            index += 1
    return labels


def parse_prometheus(text, accepted_names):
    rows = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        first, separator, value_text = line.rpartition(" ")
        if not separator:
            continue
        if "{" in first and first.endswith("}"):
            name, label_text = first.split("{", 1)
            labels = parse_labels(label_text[:-1])
        else:
            name, labels = first, {}
        if name not in accepted_names:
            continue
        try:
            value = float(value_text)
        except ValueError:
            continue
        rows.append((name, labels, value))
    return rows


def pcie_metadata(text):
    metadata = {}
    for _, labels, value in parse_prometheus(text, {"qnap_pcie_device_snapshot_present"}):
        if value <= 0:
            continue
        bdf = labels.get("bdf", "").lower()
        if not bdf:
            continue
        metadata[bdf] = {
            "slot": labels.get("slot", ""),
            "model": labels.get("model", ""),
            "category": labels.get("category", ""),
        }
    return metadata


def scan_snmp_system(text):
    rows = []
    for _, labels, rpm in parse_prometheus(text, {"qnap_snmp_fan_speed_rpm"}):
        if rpm < 0 or rpm > 200000:
            continue
        fan_id = labels.get("fan_id") or labels.get("index") or fan_number(labels.get("fan_name", ""))
        rows.append((str(fan_id or ""), labels, rpm))
    rows.sort(key=lambda item: (int(item[0]) if item[0].isdigit() else 999999, item[0], sorted(item[1].items())))
    fans = []
    for sequence, (fan_id, labels, rpm) in enumerate(rows, 1):
        stable_id = fan_id or str(sequence)
        fans.append({
            "uid": f"snmp-system-{normalize(stable_id) or sequence}",
            "name": f"系统风扇 {sequence}",
            "type": "system",
            "source": "snmp",
            "rpm": rpm,
            "channel": stable_id,
            "chip": "qnap-snmp",
            "bdf": "",
            "slot": "",
            "model": "",
            "classification": "qnap_snmp_system_table",
        })
    return fans


def scan_pcie_hwmon(metadata):
    patterns = [
        os.path.join(SYS_ROOT, "bus", "pci", "devices", "*", "hwmon", "hwmon*", "fan*_input"),
        os.path.join(SYS_ROOT, "bus", "pci", "devices", "*", "*", "hwmon", "hwmon*", "fan*_input"),
    ]
    seen = set()
    fans = []
    for pattern in patterns:
        for input_path in sorted(glob.glob(pattern)):
            real_path = os.path.realpath(input_path)
            bdf = extract_bdf(real_path)
            if not bdf:
                continue
            match = FAN_FILE_RE.search(os.path.basename(input_path))
            if not match:
                continue
            channel = f"fan{int(match.group(1))}"
            identity = (canonical_path(input_path), channel)
            if identity in seen:
                continue
            seen.add(identity)
            rpm = read_rpm(input_path)
            if rpm is None:
                continue
            directory = os.path.dirname(input_path)
            label = read_text(os.path.join(directory, f"{channel}_label"))
            chip = read_text(os.path.join(directory, "name"), "hwmon")
            info = metadata.get(bdf, {})
            number = fan_number(channel) or "1"
            parts = [part for part in (info.get("slot", ""), info.get("model", "")) if part and part != "未标记"]
            prefix = " · ".join(parts) if parts else bdf
            name = label or f"{prefix} · 风扇 {number}"
            fans.append({
                "uid": f"pcie-{bdf}-{channel}-{short_hash(identity[0])}",
                "name": name,
                "type": "pcie",
                "source": "pcie_hwmon",
                "rpm": rpm,
                "channel": channel,
                "chip": chip,
                "bdf": bdf,
                "slot": info.get("slot", ""),
                "model": info.get("model", ""),
                "classification": "pcie_device_hwmon",
            })
    return fans


def scan_pcie_fallback(text, direct_bdfs):
    unique = {}
    for _, labels, rpm in parse_prometheus(text, {"qnap_pcie_sensor_fan_rpm"}):
        bdf = labels.get("bdf", "").lower()
        if not bdf or bdf in direct_bdfs or rpm < 0 or rpm > 200000:
            continue
        channel = labels.get("channel") or labels.get("sensor") or "fan1"
        number = fan_number(channel) or "1"
        slot = labels.get("slot", "")
        model = labels.get("model", "")
        parts = [part for part in (slot, model) if part and part != "未标记"]
        prefix = " · ".join(parts) if parts else bdf
        uid = f"pcie-{bdf}-fallback-fan{number}"
        unique[uid] = {
            "uid": uid,
            "name": f"{prefix} · 风扇 {number}",
            "type": "pcie",
            "source": "pcie_exporter",
            "rpm": rpm,
            "channel": f"fan{number}",
            "chip": "pcie-exporter",
            "bdf": bdf,
            "slot": slot,
            "model": model,
            "classification": "pcie_exporter_fallback",
        }
    return list(unique.values())


def model_declared_counts():
    counts = {"system": 0, "cpu": 0, "path": ""}
    for path in MODEL_CONFIG_CANDIDATES:
        text = read_text(path)
        if not text:
            continue
        section = ""
        local = {"system": 0, "cpu": 0}
        found = False
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith(("#", ";")):
                continue
            if line.startswith("[") and "]" in line:
                section = re.sub(r"\s+", " ", line[1:line.index("]")].strip().lower())
                continue
            if section not in ("system fan", "cpu fan") or "=" not in line:
                continue
            key = line.split("=", 1)[0].strip()
            match = re.fullmatch(r"(?i)fan[_-]?(\d+)", key)
            if not match:
                continue
            role = "cpu" if section == "cpu fan" else "system"
            local[role] = max(local[role], int(match.group(1)))
            found = True
        if found:
            counts.update(local)
            counts["path"] = path
            break
    return counts



def scan_qnap8528_hwmon():
    counts = model_declared_counts()
    fans = []
    pattern = os.path.join(SYS_ROOT, "class", "hwmon", "hwmon*")
    for directory in sorted(glob.glob(pattern)):
        chip = read_text(os.path.join(directory, "name"), "hwmon")
        if "qnap8528" not in normalize(chip):
            continue
        inputs = []
        for input_path in sorted(glob.glob(os.path.join(directory, "fan*_input"))):
            match = FAN_FILE_RE.search(os.path.basename(input_path))
            if not match:
                continue
            rpm = read_rpm(input_path)
            if rpm is None:
                continue
            number = int(match.group(1))
            channel = "fan" + str(number)
            label = read_text(os.path.join(directory, channel + "_label"))
            inputs.append(
                {
                    "number": number,
                    "channel": channel,
                    "label": label,
                    "rpm": rpm,
                    "path": input_path,
                }
            )
        inputs.sort(key=lambda item: item["number"])
        if not inputs:
            continue

        cpu_positions = set()
        system_positions = set()
        total_declared = counts["system"] + counts["cpu"]
        if counts["cpu"] > 0 and len(inputs) >= total_declared:
            cpu_positions.update(range(counts["system"], total_declared))
        if counts["system"] > 0 and len(inputs) >= counts["system"]:
            system_positions.update(range(counts["system"]))

        cpu_sequence = 0
        for position, item in enumerate(inputs):
            label_key = item["label"].lower()
            if "cpu" in label_key or position in cpu_positions:
                fan_type = "cpu"
                cpu_sequence += 1
                name = "CPU风扇" if cpu_sequence == 1 else "CPU风扇 " + str(cpu_sequence)
                classification = "hwmon_label_cpu" if "cpu" in label_key else "qnap_model_declared_cpu"
            elif position in system_positions:
                fan_type = "system"
                name = item["label"] or "QNAP EC 系统风扇 " + str(position + 1)
                classification = "qnap_model_declared_system"
            else:
                fan_type = "qnap_ec"
                name = item["label"] or "QNAP EC 风扇 " + str(position + 1) + "（未分类）"
                classification = "qnap8528_unclassified"
            fans.append({
                "uid": "qnap8528-" + item["channel"] + "-" + short_hash(canonical_path(item["path"])),
                "name": name,
                "type": fan_type,
                "source": "qnap8528_hwmon",
                "rpm": item["rpm"],
                "channel": item["channel"],
                "chip": chip,
                "bdf": "",
                "slot": "",
                "model": "",
                "classification": classification,
            })

    diagnostics = {
        "detected_count": len(fans),
        "model_system_count": counts["system"],
        "model_cpu_count": counts["cpu"],
        "model_path": counts["path"],
    }
    return fans, diagnostics


def run_hal(arguments):
    hal_path = os.path.join(HOST_ROOT, "sbin", "hal_app")
    chroot_path = shutil.which("chroot")
    if not chroot_path or not os.path.isfile(hal_path):
        return "", False
    command = [chroot_path, HOST_ROOT, "/sbin/hal_app"] + list(arguments)
    try:
        result = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=HAL_TIMEOUT,
            check=False,
            env={"PATH": "/sbin:/bin:/usr/sbin:/usr/bin"},
        )
    except (OSError, subprocess.SubprocessError):
        return "", False
    output = result.stdout or ""
    return output, result.returncode == 0 or bool(output.strip())


def parse_hal_counts(text):
    lines = [line.rstrip() for line in text.splitlines() if line.strip() and not set(line.strip()) <= {"="}]
    for header_index, header_line in enumerate(lines):
        if "enc_sys_id" not in header_line or "fan_no" not in header_line or "cpu_fan_no" not in header_line:
            continue
        headers = re.split(r"\s+", header_line.strip())
        for row in lines[header_index + 1:]:
            if "enc_sys_id" in row or row.lower().startswith("enclosure"):
                continue
            # hal_app normally emits tab-separated columns; preserve empty WWN columns.
            columns = row.split("\t") if "\t" in row else re.split(r"\s+", row.strip())
            columns = [column.strip() for column in columns]
            if len(columns) == len(headers):
                mapping = dict(zip(headers, columns))
            elif len(columns) > len(headers):
                # Extra empty/status fields occasionally appear. Align the stable numeric tail.
                mapping = {}
                tail_names = [name for name in ("disk_no", "fan_no", "cpu_fan_no", "temp_no", "gpio_no") if name in headers]
                tail_values = columns[-len(tail_names):] if tail_names else []
                mapping.update(dict(zip(tail_names, tail_values)))
                if "root" in columns:
                    mapping["enc_sys_id"] = "root"
            else:
                continue
            if mapping.get("enc_sys_id") != "root":
                continue
            try:
                return int(mapping.get("fan_no", "0")), int(mapping.get("cpu_fan_no", "0"))
            except ValueError:
                continue
    return 0, 0


def parse_rpm(output):
    match = RPM_RE.search(output or "")
    if not match:
        return None
    try:
        value = float(match.group(1))
    except ValueError:
        return None
    if value < 0 or value > 200000:
        return None
    return value


def scan_hal_cpu_uncached(snmp_system_count):
    model_counts = model_declared_counts()
    enum_output, hal_available = run_hal(["--se_enum"])
    hal_system, hal_cpu = parse_hal_counts(enum_output)
    if hal_system <= 0 and hal_cpu <= 0:
        info_output, info_available = run_hal(["--se_getinfo=0"])
        hal_available = hal_available or info_available
        parsed_system, parsed_cpu = parse_hal_counts(info_output)
        hal_system = parsed_system or hal_system
        hal_cpu = parsed_cpu or hal_cpu

    system_count = hal_system or model_counts["system"] or snmp_system_count
    cpu_count = hal_cpu or model_counts["cpu"]
    count_source = "hal" if (hal_system or hal_cpu) else ("model_config" if model_counts["path"] else "none")

    probe_limit = min(HAL_MAX_INDEX, max(4, system_count + cpu_count + 2))
    probed = []
    for index in range(probe_limit):
        output, available = run_hal(["--se_sys_get_fan", "enc_sys_id=root", f"obj_index={index}"])
        hal_available = hal_available or available
        rpm = parse_rpm(output)
        if rpm is None:
            continue
        probed.append({"index": index, "rpm": rpm, "output": output})

    cpu_candidates = []
    explicit = [item for item in probed if "cpu" in item["output"].lower()]
    if explicit:
        cpu_candidates = explicit[:cpu_count or len(explicit)]
    elif cpu_count > 0:
        expected_indices = set(range(system_count, system_count + cpu_count))
        indexed = [item for item in probed if item["index"] in expected_indices]
        # Only trust positional classification when every declared CPU channel was readable.
        if len(indexed) == cpu_count:
            cpu_candidates = indexed

    fans = []
    for sequence, item in enumerate(sorted(cpu_candidates, key=lambda row: row["index"]), 1):
        fans.append({
            "uid": f"hal-cpu-{sequence}",
            "name": "CPU风扇" if sequence == 1 else f"CPU风扇 {sequence}",
            "type": "cpu",
            "source": "qnap_hal",
            "rpm": item["rpm"],
            "channel": str(item["index"]),
            "chip": "qnap-hal",
            "bdf": "",
            "slot": "",
            "model": "",
            "classification": "hal_explicit_cpu" if item in explicit else "hal_declared_cpu_index",
        })

    diagnostics = {
        "available": 1 if hal_available else 0,
        "system_count": system_count,
        "cpu_count": cpu_count,
        "hal_system_count": hal_system,
        "hal_cpu_count": hal_cpu,
        "model_system_count": model_counts["system"],
        "model_cpu_count": model_counts["cpu"],
        "model_path": model_counts["path"],
        "count_source": count_source,
        "probed_count": len(probed),
        "cpu_detected": len(fans),
    }
    return fans, diagnostics


def scan_hal_cpu(snmp_system_count):
    global hal_cache_value, hal_cache_time

    now = time.monotonic()
    with hal_cache_lock:
        if (
            hal_cache_value is not None
            and (now - hal_cache_time) < HAL_REFRESH_SECONDS
        ):
            return hal_cache_value

    result = scan_hal_cpu_uncached(snmp_system_count)

    with hal_cache_lock:
        hal_cache_value = result
        hal_cache_time = now

    return result


def label_block(labels):
    return "{" + ",".join(f'{key}="{prom_escape(value)}"' for key, value in labels.items()) + "}"


def build_metrics():
    errors = []
    try:
        pcie_text = fetch_text(PCIE_URL)
    except Exception as exc:
        pcie_text = ""
        errors.append("pcie:" + str(exc))
    try:
        snmp_text = fetch_text(SNMP_URL)
    except Exception as exc:
        snmp_text = ""
        errors.append("snmp:" + str(exc))

    snmp_system = scan_snmp_system(snmp_text)
    hal_cpu, hal_diag = scan_hal_cpu(len(snmp_system))
    qnap8528_hwmon, qnap8528_diag = scan_qnap8528_hwmon()
    selected_qnap8528 = []
    for fan in qnap8528_hwmon:
        if fan["type"] == "cpu" and hal_cpu:
            continue
        if fan["type"] == "system" and snmp_system:
            continue
        selected_qnap8528.append(fan)
    metadata = pcie_metadata(pcie_text)
    pcie_direct = scan_pcie_hwmon(metadata)
    direct_bdfs = {fan["bdf"] for fan in pcie_direct if fan.get("bdf")}
    pcie_fallback = scan_pcie_fallback(pcie_text, direct_bdfs)

    # Prefer native QNAP sources, then fill missing CPU/system channels from
    # the read-only qnap8528 hwmon interface. Unclassified EC channels are
    # retained for testing instead of being guessed as CPU fans.
    merged = snmp_system + hal_cpu + selected_qnap8528 + pcie_direct + pcie_fallback
    unique = {}
    for fan in merged:
        unique[fan["uid"]] = fan
    merged = sorted(unique.values(), key=lambda item: (item["type"], item["name"], item["uid"]))

    source_counts = Counter(fan["source"] for fan in merged)
    type_counts = Counter(fan["type"] for fan in merged)
    now = time.time()
    lines = [
        "# HELP qnap_fan_collector_up Unified fan collector status.",
        "# TYPE qnap_fan_collector_up gauge",
        f'qnap_fan_collector_up{{host="{prom_escape(HOSTNAME)}"}} 1',
        "# HELP qnap_fan_speed_rpm Fan speed in revolutions per minute from non-overlapping QNAP sources.",
        "# TYPE qnap_fan_speed_rpm gauge",
    ]
    for fan in merged:
        labels = {
            "host": HOSTNAME,
            "fan_uid": fan["uid"],
            "fan_name": fan["name"],
            "fan_type": fan["type"],
            "source": fan["source"],
            "classification": fan.get("classification", ""),
            "channel": fan.get("channel", ""),
            "chip": fan.get("chip", ""),
            "bdf": fan.get("bdf", ""),
            "slot": fan.get("slot", ""),
            "model": fan.get("model", ""),
        }
        lines.append(f'qnap_fan_speed_rpm{label_block(labels)} {fan["rpm"]:.3f}')

    lines.extend([
        "# HELP qnap_fan_detected_count Number of fans currently detected from the selected non-overlapping sources.",
        "# TYPE qnap_fan_detected_count gauge",
        f'qnap_fan_detected_count{{host="{prom_escape(HOSTNAME)}"}} {len(merged)}',
        "# HELP qnap_fan_source_detected_count Number of final fans selected from each source.",
        "# TYPE qnap_fan_source_detected_count gauge",
    ])
    for source in ("snmp", "qnap_hal", "qnap8528_hwmon", "pcie_hwmon", "pcie_exporter"):
        lines.append(f'qnap_fan_source_detected_count{{host="{prom_escape(HOSTNAME)}",source="{source}"}} {source_counts.get(source, 0)}')
    lines.extend([
        "# HELP qnap_fan_type_detected_count Number of final fans by detected type.",
        "# TYPE qnap_fan_type_detected_count gauge",
    ])
    for fan_type in ("cpu", "system", "qnap_ec", "pcie"):
        lines.append(f'qnap_fan_type_detected_count{{host="{prom_escape(HOSTNAME)}",fan_type="{fan_type}"}} {type_counts.get(fan_type, 0)}')
    lines.extend([
        "# HELP qnap_fan_hal_available Whether the host QNAP hal_app command could be accessed read-only.",
        "# TYPE qnap_fan_hal_available gauge",
        f'qnap_fan_hal_available{{host="{prom_escape(HOSTNAME)}"}} {hal_diag["available"]}',
        "# HELP qnap_fan_hal_probe_info HAL and model configuration fan counts used for CPU fan discovery.",
        "# TYPE qnap_fan_hal_probe_info gauge",
        f'qnap_fan_hal_probe_info{{host="{prom_escape(HOSTNAME)}",count_source="{prom_escape(hal_diag["count_source"])}",model_path="{prom_escape(hal_diag["model_path"])}",system_count="{hal_diag["system_count"]}",cpu_count="{hal_diag["cpu_count"]}",hal_system_count="{hal_diag["hal_system_count"]}",hal_cpu_count="{hal_diag["hal_cpu_count"]}",model_system_count="{hal_diag["model_system_count"]}",model_cpu_count="{hal_diag["model_cpu_count"]}",probed_count="{hal_diag["probed_count"]}",cpu_detected="{hal_diag["cpu_detected"]}"}} 1',
        "# HELP qnap_fan_qnap8528_hwmon_info Passive qnap8528 hwmon discovery information.",
        "# TYPE qnap_fan_qnap8528_hwmon_info gauge",
        f'qnap_fan_qnap8528_hwmon_info{{host="{prom_escape(HOSTNAME)}",model_path="{prom_escape(qnap8528_diag["model_path"])}",model_system_count="{qnap8528_diag["model_system_count"]}",model_cpu_count="{qnap8528_diag["model_cpu_count"]}",detected_count="{qnap8528_diag["detected_count"]}"}} 1',
        "# HELP qnap_fan_last_refresh_timestamp_seconds Unix timestamp of the latest completed refresh.",
        "# TYPE qnap_fan_last_refresh_timestamp_seconds gauge",
        f'qnap_fan_last_refresh_timestamp_seconds{{host="{prom_escape(HOSTNAME)}"}} {now:.3f}',
    ])
    if errors:
        lines.append("# upstream warnings: " + " | ".join(error.replace("\n", " ") for error in errors))
    return "\n".join(lines) + "\n"


def refresh_loop():
    global metrics_payload, last_success
    while True:
        started = time.monotonic()
        try:
            payload = build_metrics()
            with metrics_lock:
                metrics_payload = payload
                last_success = time.time()
        except Exception as exc:
            failure = (
                "# HELP qnap_fan_collector_up Unified fan collector status.\n"
                "# TYPE qnap_fan_collector_up gauge\n"
                f'qnap_fan_collector_up{{host="{prom_escape(HOSTNAME)}"}} 0\n'
                f'# collector error: {str(exc).replace(chr(10), " ")}\n'
            )
            with metrics_lock:
                metrics_payload = failure
        elapsed = time.monotonic() - started
        time.sleep(max(0.2, REFRESH_SECONDS - elapsed))


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path in ("/health", "/health/"):
            with metrics_lock:
                healthy = last_success > 0 and (time.time() - last_success) < max(30.0, REFRESH_SECONDS * 5)
            payload = ("ok\n" if healthy else "starting\n").encode("utf-8")
            self.send_response(200 if healthy else 503)
        elif self.path in ("/metrics", "/metrics/"):
            with metrics_lock:
                payload = metrics_payload.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
        else:
            payload = b"not found\n"
            self.send_response(404)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format_string, *args):
        return


def main():
    thread = threading.Thread(target=refresh_loop, name="qnap-fan-refresh", daemon=True)
    thread.start()
    print(
        f"QNAP fan exporter listening on :{PORT}; refresh={REFRESH_SECONDS}s; "
        f"system=SNMP; cpu=QNAP-HAL/qnap8528-hwmon; pcie=PCIe-hwmon; host_root={HOST_ROOT}",
        flush=True,
    )
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
