"""Theme settings saved per user: accent colour, glass blur, surface opacity and
wallpaper, separately for the dashboard and the admin pages."""
from __future__ import annotations

import re
from typing import Any

SCOPES = ("dashboard", "admin")
WALLPAPER_KINDS = ("none", "image", "video", "gradient", "particles", "stars")
UPLOADED_KINDS = ("image", "video")
PALETTES = ("accent", "aurora", "sunset", "ocean", "forest")
MOBILE_MOTION = ("static", "animate")
ASSET_PATTERN = re.compile(r"^wp_[A-Za-z0-9_-]{16,40}$")
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _clamp(value: Any, low: int, high: int, default: int | None) -> int | None:
    if value is None or isinstance(value, bool):
        return default
    try:
        number = int(round(float(value)))
    except (TypeError, ValueError, OverflowError):
        return default
    return max(low, min(high, number))


def normalize_scope(raw: Any) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    accent = raw.get("accent")
    wallpaper = raw.get("wallpaper") if isinstance(raw.get("wallpaper"), dict) else {}
    kind = wallpaper.get("kind") if wallpaper.get("kind") in WALLPAPER_KINDS else "none"
    asset = wallpaper.get("asset")
    asset = asset if isinstance(asset, str) and ASSET_PATTERN.match(asset) else None
    if kind not in UPLOADED_KINDS:
        asset = None
    elif asset is None:
        kind = "none"
    return {
        "accent": accent.lower() if isinstance(accent, str) and _HEX.match(accent) else None,
        "blur": _clamp(raw.get("blur"), 0, 40, None),
        "opacity": _clamp(raw.get("opacity"), 30, 100, None),
        "wallpaper": {
            "kind": kind,
            "asset": asset,
            "palette": wallpaper.get("palette") if wallpaper.get("palette") in PALETTES else "aurora",
            "dim": _clamp(wallpaper.get("dim"), 0, 80, 30),
            "blur": _clamp(wallpaper.get("blur"), 0, 30, 0),
            "mobile": wallpaper.get("mobile") if wallpaper.get("mobile") in MOBILE_MOTION else "static",
        },
    }


def normalize_theme(raw: Any) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    return {scope: normalize_scope(raw.get(scope)) for scope in SCOPES}


def referenced_assets(theme: dict[str, Any]) -> list[tuple[str, str, str]]:
    """(scope, kind, asset) for every uploaded wallpaper the theme uses."""
    found = []
    for scope in SCOPES:
        wallpaper = theme.get(scope, {}).get("wallpaper", {})
        if wallpaper.get("kind") in UPLOADED_KINDS and wallpaper.get("asset"):
            found.append((scope, wallpaper["kind"], wallpaper["asset"]))
    return found


def drop_asset(theme: dict[str, Any], asset: str) -> bool:
    """Turns off any wallpaper that uses `asset`; True when something changed."""
    changed = False
    for scope in SCOPES:
        wallpaper = theme.get(scope, {}).get("wallpaper", {})
        if wallpaper.get("asset") == asset:
            wallpaper.update({"kind": "none", "asset": None})
            changed = True
    return changed
