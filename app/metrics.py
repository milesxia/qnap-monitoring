from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from typing import Iterable

_METRIC_RE = re.compile(
    r"^(?P<name>[a-zA-Z_:][a-zA-Z0-9_:]*)(?:\{(?P<labels>.*)\})?\s+(?P<value>[^\s]+)(?:\s+\d+)?$"
)


@dataclass(frozen=True)
class MetricSample:
    name: str
    labels: dict[str, str]
    value: float

    @property
    def labels_json(self) -> str:
        return json.dumps(self.labels, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    @property
    def labels_hash(self) -> str:
        return hashlib.sha256(self.labels_json.encode("utf-8")).hexdigest()


def _parse_labels(raw: str) -> dict[str, str]:
    labels: dict[str, str] = {}
    if not raw:
        return labels
    i = 0
    n = len(raw)
    while i < n:
        while i < n and raw[i] in " ,":
            i += 1
        start = i
        while i < n and raw[i] not in "=,":
            i += 1
        key = raw[start:i].strip()
        if not key or i >= n or raw[i] != "=":
            break
        i += 1
        if i >= n or raw[i] != '"':
            break
        i += 1
        value: list[str] = []
        escaped = False
        while i < n:
            ch = raw[i]
            i += 1
            if escaped:
                value.append({"n": "\n", "t": "\t", "r": "\r"}.get(ch, ch))
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                break
            else:
                value.append(ch)
        labels[key] = "".join(value)
        while i < n and raw[i] != ",":
            i += 1
        if i < n:
            i += 1
    return labels


def parse_prometheus_text(text: str) -> list[MetricSample]:
    samples: list[MetricSample] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = _METRIC_RE.match(line)
        if not match:
            continue
        raw_value = match.group("value")
        try:
            value = float(raw_value)
        except ValueError:
            continue
        if not math.isfinite(value):
            continue
        samples.append(
            MetricSample(
                name=match.group("name"),
                labels=_parse_labels(match.group("labels") or ""),
                value=value,
            )
        )
    return samples


def label_match(labels: dict[str, str], required: dict[str, str] | None) -> bool:
    if not required:
        return True
    return all(labels.get(key) == value for key, value in required.items())


def first_matching(
    samples: Iterable[MetricSample],
    name: str,
    labels: dict[str, str] | None = None,
) -> MetricSample | None:
    for sample in samples:
        if sample.name == name and label_match(sample.labels, labels):
            return sample
    return None
