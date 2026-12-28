"""Theme settings saved per user: accent colour, glass blur, surface opacity, card
corners, icon shape and wallpaper (with an optional separate phone wallpaper),
separately for the dashboard and the admin pages."""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

SCOPES = ("dashboard", "admin")
# "scene" is one of the drawn landscapes; it is what everyone starts with.
WALLPAPER_KINDS = ("scene", "image", "video", "gradient", "particles", "stars", "url")
SCENES = ("hills", "wheat", "night", "pines")
UPLOADED_KINDS = ("image", "video")
PALETTES = ("accent", "aurora", "sunset", "ocean", "forest")
MOBILE_MOTION = ("static", "animate")
PHONE_KINDS = ("same", "image", "url")
ICON_SHAPES = ("rounded", "square", "circle")
MAX_URL = 1000
# Characters that could break out of a CSS url("...") or are never in a real address.
_URL_UNSAFE = re.compile(r"[\s\"'()<>\\]")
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


def clean_url(value: Any) -> str | None:
    """An http(s) image address usable as a wallpaper, or None."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > MAX_URL or _URL_UNSAFE.search(text):
        return None
    try:
        parsed = urlsplit(text)
    except ValueError:
        return None
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        return None
    return text


def normalize_scope(raw: Any) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    accent = raw.get("accent")
    wallpaper = raw.get("wallpaper") if isinstance(raw.get("wallpaper"), dict) else {}
    kind = wallpaper.get("kind") if wallpaper.get("kind") in WALLPAPER_KINDS else "scene"
    asset = wallpaper.get("asset")
    asset = asset if isinstance(asset, str) and ASSET_PATTERN.match(asset) else None
    if kind not in UPLOADED_KINDS:
        asset = None
    elif asset is None:
        kind = "scene"
    url = clean_url(wallpaper.get("url"))
    if kind == "url" and url is None:
        kind = "scene"
    phone = wallpaper.get("phone") if wallpaper.get("phone") in PHONE_KINDS else "same"
    phone_asset = wallpaper.get("phone_asset")
    phone_asset = phone_asset if isinstance(phone_asset, str) and ASSET_PATTERN.match(phone_asset) else None
    phone_url = clean_url(wallpaper.get("phone_url"))
    if (phone == "image" and phone_asset is None) or (phone == "url" and phone_url is None):
        phone = "same"
    return {
        "accent": accent.lower() if isinstance(accent, str) and _HEX.match(accent) else None,
        "blur": _clamp(raw.get("blur"), 0, 40, None),
        "opacity": _clamp(raw.get("opacity"), 30, 100, None),
        "card_radius": _clamp(raw.get("card_radius"), 0, 28, None),
        "icon_shape": raw.get("icon_shape") if raw.get("icon_shape") in ICON_SHAPES else "rounded",
        "wallpaper": {
            "kind": kind,
            "asset": asset,
            "scene": wallpaper.get("scene") if wallpaper.get("scene") in SCENES else "hills",
            "palette": wallpaper.get("palette") if wallpaper.get("palette") in PALETTES else "aurora",
            "dim": _clamp(wallpaper.get("dim"), 0, 80, 30),
            "blur": _clamp(wallpaper.get("blur"), 0, 30, 0),
            "mobile": wallpaper.get("mobile") if wallpaper.get("mobile") in MOBILE_MOTION else "static",
            "url": url,
            # Phones can show their own picture: "same" follows the wallpaper above.
            "phone": phone,
            "phone_asset": phone_asset if phone == "image" else None,
            "phone_url": phone_url if phone == "url" else None,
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
        if wallpaper.get("phone") == "image" and wallpaper.get("phone_asset"):
            found.append((scope, "image", wallpaper["phone_asset"]))
    return found


def drop_asset(theme: dict[str, Any], asset: str) -> bool:
    """Turns off any wallpaper that uses `asset`; True when something changed."""
    changed = False
    for scope in SCOPES:
        wallpaper = theme.get(scope, {}).get("wallpaper", {})
        if wallpaper.get("asset") == asset:
            wallpaper.update({"kind": "scene", "asset": None})
            changed = True
        if wallpaper.get("phone_asset") == asset:
            wallpaper.update({"phone": "same", "phone_asset": None})
            changed = True
    return changed
