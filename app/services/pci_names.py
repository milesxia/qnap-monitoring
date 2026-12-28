"""Names for PCIe cards the collector only knows by number ("NVIDIA 0x1fb1" -> "NVIDIA T400 4GB")."""
from __future__ import annotations

import gzip
import re
from functools import lru_cache
from pathlib import Path

from app.metrics import MetricSample

DATABASE = Path(__file__).resolve().parents[1] / "assets" / "pci.ids.gz"
_LEGAL = re.compile(r",?\s*\b(Corporation|Corp\.?|Incorporated|Inc\.?|Co\.?,? Ltd\.?|Ltd\.?|Limited|LLC|Technologies|Technology|Electronics|Semiconductor|Communications)\b\.?", re.I)
_SHORT = {"10de": "NVIDIA", "1002": "AMD", "1022": "AMD", "8086": "Intel", "15b3": "Mellanox", "14e4": "Broadcom", "1000": "Broadcom", "10ec": "Realtek"}


@lru_cache(maxsize=256)
def lookup(vendor_id: str, device_id: str) -> tuple[str, str]:
    """(vendor, device) as the PCI ID database spells them; empty when unknown."""
    vendor = ""
    try:
        with gzip.open(DATABASE, "rt", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if vendor:
                    if not line.startswith("\t"):
                        break
                    if line[1:5] == device_id:
                        return vendor, line[5:].strip()
                elif line.startswith(vendor_id + " "):
                    vendor = line[4:].strip()
    except OSError:
        return "", ""
    return vendor, ""


def card_name(vendor_id: str, device_id: str) -> str:
    vendor, device = lookup(vendor_id.lower(), device_id.lower())
    maker = _SHORT.get(vendor_id.lower()) or re.sub(r"\s+", " ", _LEGAL.sub("", re.sub(r"\s*[\[(].*?[\])]", "", vendor))).strip(" ,")
    if not device:
        return ""
    # "TU117GL [T400 4GB]" is a chip and the name people know it by.
    known = re.search(r"\[([^\]]+)\]\s*$", device)
    name = known.group(1) if known else device
    return name if maker and name.lower().startswith(maker.lower()) else f"{maker} {name}".strip()


def with_names(samples: list[MetricSample]) -> list[MetricSample]:
    """The samples with the real card name wherever the collector could only print the number."""
    names: dict[str, str] = {}
    for item in samples:
        labels = item.labels
        if item.name == "qnap_pcie_device_snapshot_present" and re.search(r" 0x[0-9a-f]{4}$", labels.get("model", ""), re.I) \
                and labels.get("vendor_id") and labels.get("device_id"):
            name = card_name(labels["vendor_id"], labels["device_id"])
            if name:
                names[labels.get("bdf", "")] = name
    if not names:
        return samples
    return [MetricSample(item.name, {**item.labels, "model": names[item.labels["bdf"]]}, item.value)
            if item.labels.get("bdf") in names and re.search(r" 0x[0-9a-f]{4}$", item.labels.get("model", ""), re.I) else item for item in samples]
