"""Docker-Panel portable backup parser for the schemaVersion 4 format (v2.x).

Navigation records and non-secret migration metadata are parsed into the import
plan. Service credentials (integration accounts and API keys, the Lucky
OpenToken) are kept apart under ``private_credentials``: the staged document is
sealed in the import vault, the credentials never enter a preview or plan, and
they are only used when the administrator ticks "also import accounts and keys"
at commit time, after which they are removed from the staged document.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
from pathlib import PurePosixPath
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from typing import Any

from .common import SecurityError, normalized_url

MAX_GROUPS = 512
MAX_CARDS = 5000
MAX_UPLOADS = 256
MAX_UPLOAD_TOTAL = 12 * 1024 * 1024
MAX_ASSET_BYTES = 2 * 1024 * 1024
MAX_ICON_BYTES = 512 * 1024
MAX_SETTINGS_BYTES = 256 * 1024
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:@-]{0,159}\Z")
_ALLOWED_RASTER = {"image/png", "image/jpeg", "image/webp"}
_SECRET_KEY = re.compile(r"(?i)(password|passwd|secret|token|credential|authorization|cookie|session|apikey|api_key|open.?token|private.?key)")
_VERSION = re.compile(r"v?2\.\d{1,3}(?:\.\d{1,3})?(?:[-+][A-Za-z0-9.]{1,40})?\Z")
NAMESPACE = "docker-panel:schema4"
_SECRET_PARAM = re.compile(r"(?i)(password|passwd|secret|token|api_?key|apikey|authorization|signature)")
_SECRET_QUERY = re.compile(r"(?i)([?&](?:token|api[_-]?key|apikey|password|passwd|secret|authorization|signature|sid|open.?token)=)[^&#\s]+")


def _fail(code: str, message: str, status: int = 422):
    raise SecurityError(code, message, status)


def _str(value: Any, name: str, limit: int, *, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str) or len(value) > limit:
        _fail("docker_panel.invalid_field", f"{name} must be a string of at most {limit} characters")
    if any(ord(c) < 32 and c not in "\r\n\t" or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in value):
        _fail("docker_panel.invalid_field", f"{name} contains unsupported control characters")
    if required and not value.strip():
        _fail("docker_panel.invalid_field", f"{name} is required")
    return value


def _int(value: Any, name: str, default: int = 0, minimum: int = -100000, maximum: int = 100000) -> int:
    if value is None:
        return default
    if type(value) is not int or not minimum <= value <= maximum:
        _fail("docker_panel.invalid_field", f"{name} is outside the supported integer range")
    return value


def _bool(value: Any, name: str, default: bool = False) -> bool:
    if value is None:
        return default
    if type(value) is not bool:
        _fail("docker_panel.invalid_field", f"{name} must be a boolean")
    return value


def _warn(warnings: list[dict], code: str, message: str):
    if not any(item.get("code") == code for item in warnings):
        warnings.append({"code": code, "message": message})


def _scrub(value: Any, depth: int = 0) -> Any:
    """Bounded recursive metadata scrubber. Secret-bearing keys never survive."""
    if depth > 8:
        return "[depth-limited]"
    if isinstance(value, dict):
        result = {}
        for key, item in list(value.items())[:500]:
            key_text = str(key)[:128]
            if _SECRET_KEY.search(key_text):
                continue
            result[key_text] = _scrub(item, depth + 1)
        return result
    if isinstance(value, list):
        return [_scrub(item, depth + 1) for item in value[:1000]]
    if isinstance(value, str):
        text = value[:8192]
        # Some Docker-Panel settings are JSON serialized inside string fields.
        # Parse and scrub them recursively so nested token/password keys do not survive.
        if text.lstrip().startswith(("{", "[")):
            try:
                nested = json.loads(text)
            except (json.JSONDecodeError, RecursionError):
                nested = None
            if isinstance(nested, (dict, list)):
                return json.dumps(_scrub(nested, depth + 1), ensure_ascii=False, separators=(",", ":"))[:8192]
        text = _SECRET_QUERY.sub(r"\1[redacted]", text)
        # Never retain URL userinfo in migration metadata.
        text = re.sub(r"(?i)(https?://)[^/@\s]+:[^/@\s]+@", r"\1[redacted]@", text)
        return text
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return str(value)[:500]


def _strip_secret_params(raw: str) -> str:
    """Drop query/fragment parameters whose names look like credentials."""
    parts = urlsplit(raw)

    def clean(text: str) -> str:
        pairs = parse_qsl(text, keep_blank_values=True, max_num_fields=100)
        kept = [(k, v) for k, v in pairs if not (_SECRET_PARAM.search(k) or k.casefold() in {"sid", "auth", "key"})]
        return urlencode(kept)

    fragment = parts.fragment
    if "?" in fragment:
        head, tail = fragment.rsplit("?", 1)
        tail = clean(tail)
        fragment = f"{head}?{tail}" if tail else head
    return urlunsplit((parts.scheme, parts.netloc, parts.path, clean(parts.query), fragment))


def _safe_url(value: Any, field: str, warnings: list[dict], title: str = "", stripped: list[str] | None = None) -> str:
    raw = _str(value, field, 2048)
    if not raw:
        return ""
    try:
        return normalized_url(raw) or ""
    except SecurityError as exc:
        if exc.code == "secret_in_url" and stripped is not None:
            try:
                cleaned = normalized_url(_strip_secret_params(raw)) or ""
            except (SecurityError, ValueError):
                cleaned = ""
            if cleaned:
                if title and title not in stripped:
                    stripped.append(title)
                return cleaned
        _warn(warnings, "docker_panel.invalid_or_secret_url", "One or more source URLs were not imported because they were invalid or contained embedded credentials; the redacted source value remains in migration metadata.")
        return ""


def _mime(raw: bytes) -> str | None:
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    if raw.startswith(b"\x00\x00\x01\x00"):
        return "image/x-icon"
    prefix = raw[:512].lstrip(b"\xef\xbb\xbf \r\n\t").lower()
    if b"<svg" in prefix and (prefix.startswith(b"<svg") or b"<?xml" in prefix):
        return "image/svg+xml"
    return None


def _safe_uploads(value: Any, warnings: list[dict]) -> tuple[dict[str, dict], list[dict]]:
    if value is None:
        value = []
    if not isinstance(value, list) or len(value) > MAX_UPLOADS:
        _fail("docker_panel.upload_limit", "The backup contains too many uploaded assets")
    by_path: dict[str, dict] = {}
    source_assets: list[dict] = []
    total = 0
    for item in value:
        if not isinstance(item, dict):
            _fail("docker_panel.invalid_upload", "An uploaded asset descriptor is invalid")
        path = _str(item.get("path"), "uploads.path", 512, required=True)
        pure = PurePosixPath(path)
        if path.startswith("/") or "\\" in path or pure.is_absolute() or any(part in {"", ".", ".."} for part in path.split("/")):
            _fail("docker_panel.unsafe_upload_path", "An uploaded asset path is unsafe")
        if not (path.startswith("icons/") or path.startswith("backgrounds/")):
            _warn(warnings, "docker_panel.unknown_upload_path", "An uploaded asset outside the supported icons/backgrounds directories was not imported.")
            continue
        if path in by_path:
            _fail("docker_panel.duplicate_upload_path", "The backup contains a duplicate uploaded asset path")
        encoded = _str(item.get("contentBase64"), "uploads.contentBase64", ((MAX_ASSET_BYTES + 2) // 3) * 4, required=True)
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            _fail("docker_panel.invalid_upload_base64", "An uploaded asset is not valid Base64")
        if not raw or len(raw) > MAX_ASSET_BYTES:
            _warn(warnings, "docker_panel.asset_size_skipped", "An uploaded asset was skipped because it was empty or exceeded the 2 MiB per-file limit.")
            continue
        total += len(raw)
        if total > MAX_UPLOAD_TOTAL:
            _fail("docker_panel.upload_total_limit", "The total uploaded asset size exceeds 12 MiB")
        mime = _mime(raw)
        if mime is None:
            _warn(warnings, "docker_panel.unsupported_asset_type", "An uploaded asset with an unrecognized file signature was skipped.")
            continue
        record = {"path": path, "mime_type": mime, "raw": raw, "sha256": hashlib.sha256(raw).hexdigest(), "size_bytes": len(raw)}
        by_path[path] = record
        if path.startswith("backgrounds/") and mime in _ALLOWED_RASTER:
            source_assets.append({"asset_path": path, "mime_type": mime, "sha256": record["sha256"],
                                  "size_bytes": len(raw), "content_base64": base64.b64encode(raw).decode("ascii")})
        elif path.startswith("backgrounds/"):
            _warn(warnings, "docker_panel.background_format_skipped", "Only PNG, JPEG and WebP backgrounds are preserved as selectable migration assets.")
    return by_path, source_assets


def _layout_json(raw: Any, group_name: str, warnings: list[dict]) -> dict:
    if raw in (None, ""):
        return {}
    if not isinstance(raw, str) or len(raw) > 256 * 1024:
        _warn(warnings, "docker_panel.layout_skipped", f"The layout for group {group_name} was skipped because its serialized value exceeded the supported limit.")
        return {}
    try:
        value = json.loads(raw)
    except (json.JSONDecodeError, RecursionError):
        _warn(warnings, "docker_panel.layout_invalid", f"The layout for group {group_name} was invalid and was not applied.")
        return {}
    if value == {} or value == []:
        return {}
    if not isinstance(value, dict) or value.get("version") != 1 or not isinstance(value.get("profiles", []), list):
        _warn(warnings, "docker_panel.layout_version", f"The layout version for group {group_name} is not supported; card positions were left at their defaults.")
        return {}
    result = {}
    for profile in value.get("profiles", [])[:4]:
        if not isinstance(profile, dict):
            continue
        device = profile.get("device")
        if device not in {"desktop", "mobile", "tablet"}:
            continue
        columns = _int(profile.get("columns"), "layout.columns", 4, 1, 24)
        items = profile.get("items", [])
        if not isinstance(items, list) or len(items) > MAX_CARDS:
            _warn(warnings, "docker_panel.layout_items_limit", f"The {device} layout for group {group_name} was skipped because it exceeded the item limit.")
            continue
        positions = {}
        for item in items:
            if not isinstance(item, dict):
                continue
            item_id = _str(item.get("id"), "layout.item.id", 160, required=True)
            if item_id in positions:
                _fail("docker_panel.duplicate_layout_item", "The group layout contains a duplicate card identifier")
            positions[item_id] = {
                "x": _int(item.get("x"), "layout.x", 0, 0, 10000),
                "y": _int(item.get("y"), "layout.y", 0, 0, 10000),
                "w": _int(item.get("w"), "layout.w", 1, 1, 24),
                "h": _int(item.get("h"), "layout.h", 1, 1, 100),
                "columns": columns,
            }
        result[device] = positions
    return result


def parse_docker_panel(value: dict, warnings: list[dict]) -> dict:
    if value.get("app") != "Docker-Panel":
        _fail("docker_panel.invalid_marker", "The file does not contain the Docker-Panel backup marker")
    version = _str(value.get("version"), "version", 40, required=True)
    schema = value.get("schemaVersion")
    if not _VERSION.fullmatch(version.strip()):
        return {"unsupported": True, "reason": f"Docker-Panel {version} backups are not supported; Docker-Panel 2.x backups (format 4) can be imported."}
    if type(schema) is not int or schema != 4:
        return {"unsupported": True, "reason": f"This Docker-Panel {version} backup uses format {schema}; only format 4 can be imported."}
    version = version.strip()
    data = value.get("data")
    if not isinstance(data, dict):
        _fail("docker_panel.invalid_data", "The Docker-Panel backup data section is missing")
    raw_groups = data.get("groups", [])
    if not isinstance(raw_groups, list) or len(raw_groups) > MAX_GROUPS:
        _fail("docker_panel.group_limit", "The backup contains too many groups")
    upload_map, source_assets = _safe_uploads(value.get("uploads", []), warnings)
    groups: list[dict] = []
    cards: list[dict] = []
    icons: dict[str, dict] = {}
    seen_groups: set[str] = set()
    seen_cards: set[str] = set()
    card_types: dict[str, int] = {}
    group_metadata: list[dict] = []
    stripped_urls: list[str] = []
    oversized_icons: list[str] = []
    total_cards = 0

    for group in raw_groups:
        if not isinstance(group, dict):
            _fail("docker_panel.invalid_group", "A group record is invalid")
        group_id = _str(group.get("id"), "group.id", 160, required=True)
        if not _ID.fullmatch(group_id) or group_id in seen_groups:
            _fail("docker_panel.invalid_group_id", "A group identifier is invalid or duplicated")
        seen_groups.add(group_id)
        name = _str(group.get("name"), "group.name", 64, required=True)
        sort_order = _int(group.get("sortOrder"), "group.sortOrder", 0, -100000, 100000)
        groups.append({"source_id": group_id, "name": name, "sort_order": sort_order})
        layout = _layout_json(group.get("layoutJson"), name, warnings)
        group_metadata.append(_scrub({"source_id": group_id, "name": name, "group_type": group.get("groupType"),
                                      "icon": group.get("icon"), "sort_order": sort_order,
                                      "layout_profiles": layout}))
        shortcuts = group.get("shortcuts", [])
        if not isinstance(shortcuts, list):
            _fail("docker_panel.invalid_shortcuts", "A group's shortcuts field must be an array")
        for shortcut in shortcuts:
            total_cards += 1
            if total_cards > MAX_CARDS:
                _fail("docker_panel.card_limit", "The backup contains too many shortcuts")
            if not isinstance(shortcut, dict):
                _fail("docker_panel.invalid_shortcut", "A shortcut record is invalid")
            card_id = _str(shortcut.get("id"), "shortcut.id", 160, required=True)
            if not _ID.fullmatch(card_id) or card_id in seen_cards:
                _fail("docker_panel.invalid_card_id", "A shortcut identifier is invalid or duplicated")
            seen_cards.add(card_id)
            title = _str(shortcut.get("name"), "shortcut.name", 120, required=True)
            card_type = _str(shortcut.get("cardType"), "shortcut.cardType", 32)
            card_types[card_type or "unknown"] = card_types.get(card_type or "unknown", 0) + 1
            icon_path = _str(shortcut.get("icon"), "shortcut.icon", 1024)
            icon_ref = None
            if icon_path.startswith("/uploads/icons/"):
                asset_path = icon_path.removeprefix("/uploads/")
                asset = upload_map.get(asset_path)
                if asset and asset["size_bytes"] <= MAX_ICON_BYTES and asset["mime_type"] in {"image/png", "image/jpeg", "image/webp", "image/x-icon", "image/svg+xml"}:
                    icon_ref = "dpicon-" + asset["sha256"][:40]
                    icons[icon_ref] = {"icon_ref": icon_ref, "mime_type": asset["mime_type"],
                                       "content_base64": base64.b64encode(asset["raw"]).decode("ascii")}
                elif asset:
                    if title not in oversized_icons:
                        oversized_icons.append(title)
                else:
                    _warn(warnings, "docker_panel.icon_asset_missing", "A custom icon reference had no matching uploaded asset and was retained only as source metadata.")
            elif icon_path.startswith(("/integration-icons/", "/builtin-icons/")) or icon_path == "container":
                # Source-specific icon names are retained in metadata; do not guess T05 built-in IDs.
                pass
            elif icon_path:
                _warn(warnings, "docker_panel.icon_reference_unmapped", "A source icon reference could not be mapped to a T05 icon asset and was retained as metadata.")

            desktop_visible = _bool(shortcut.get("desktopVisible"), "shortcut.desktopVisible", True)
            mobile_visible = _bool(shortcut.get("mobileVisible"), "shortcut.mobileVisible", True)
            is_visible = _bool(shortcut.get("isVisible"), "shortcut.isVisible", True)
            manually_hidden = _bool(shortcut.get("isManuallyHidden"), "shortcut.isManuallyHidden", False)
            hidden = (not is_visible) or manually_hidden or (not desktop_visible and not mobile_visible)
            desktop_position = layout.get("desktop", {}).get(card_id, {})
            mobile_position = layout.get("mobile", {}).get(card_id, {})
            desktop_layout = {**desktop_position, "visible": desktop_visible}
            mobile_layout = {**mobile_position, "visible": mobile_visible}
            internal_url = _safe_url(shortcut.get("internalUrl"), "shortcut.internalUrl", warnings, title, stripped_urls)
            external_url = _safe_url(shortcut.get("externalUrl"), "shortcut.externalUrl", warnings, title, stripped_urls)
            try:
                widgets = json.loads(shortcut.get("monitorWidgetsJson") or "[]")
            except (json.JSONDecodeError, TypeError):
                widgets = []
                _warn(warnings, "docker_panel.monitor_widgets_invalid", "A monitoring widget configuration was invalid and was preserved only as an empty placeholder.")
            try:
                lucky_binding = json.loads(shortcut.get("luckyBindingJson") or "{}")
            except (json.JSONDecodeError, TypeError):
                lucky_binding = {}
                _warn(warnings, "docker_panel.lucky_binding_invalid", "A Lucky binding could not be parsed and was omitted from the imported metadata.")
            source_metadata = {
                "docker_panel": _scrub({
                    "source_version": version, "schema_version": 4, "group_type": group.get("groupType"),
                    "group_icon": group.get("icon"), "card_type": card_type, "node_id": shortcut.get("nodeId"),
                    "container_id": shortcut.get("containerId"), "container_name": shortcut.get("containerName"),
                    "container_identity": shortcut.get("containerIdentity"), "integration_id": shortcut.get("integrationId"),
                    "integration_type": shortcut.get("integrationType"), "image": shortcut.get("image"),
                    "icon_path": icon_path, "source_internal_url": shortcut.get("internalUrl"),
                    "source_external_url": shortcut.get("externalUrl"),
                    "external_url_source": shortcut.get("externalUrlSource"),
                    "lucky_integration_id": shortcut.get("luckyIntegrationId"), "lucky_binding": lucky_binding,
                    "last_lucky_url": shortcut.get("lastLuckyUrl"), "lucky_status": shortcut.get("luckyStatus"),
                    "url_mode": shortcut.get("urlMode"), "open_mode": shortcut.get("openMode"),
                    "is_auto_discovered": shortcut.get("isAutoDiscovered"), "user_edited": shortcut.get("userEdited"),
                    "is_pinned": shortcut.get("isPinned"), "is_visible": is_visible,
                    "desktop_visible": desktop_visible, "mobile_visible": mobile_visible,
                    "is_manually_hidden": manually_hidden, "monitor_cols": shortcut.get("monitorCols"),
                    "monitor_rows": shortcut.get("monitorRows"), "monitor_widgets": widgets,
                    "bookmark_icon_mode": shortcut.get("bookmarkIconMode"),
                    "bookmark_icon_background": shortcut.get("bookmarkIconBackground"),
                    "bookmark_icon_text": shortcut.get("bookmarkIconText"),
                    "bookmark_icon_color": shortcut.get("bookmarkIconColor"),
                    "external_url_revision": shortcut.get("externalUrlRevision"),
                    "created_at": shortcut.get("createdAt"), "updated_at": shortcut.get("updatedAt"),
                })
            }
            cards.append({
                "source_id": card_id, "title": title, "group_source_id": group_id,
                "internal_url": internal_url, "external_url": external_url, "icon_ref": icon_ref,
                "sort_order": _int(shortcut.get("sortOrder"), "shortcut.sortOrder", 0, -100000, 100000),
                "hidden": hidden, "desktop_layout": desktop_layout, "mobile_layout": mobile_layout,
                "source_metadata": source_metadata,
            })

    if stripped_urls:
        warnings.append({"code": "docker_panel.url_secret_removed", "cards": stripped_urls[:50],
                         "message": "Access keys were removed from these cards' addresses; add them again on the card if the link needs them: " + ", ".join(stripped_urls[:50])})
    if oversized_icons:
        warnings.append({"code": "docker_panel.icon_size_skipped", "cards": oversized_icons[:50],
                         "message": "These cards' custom icons are larger than 512 KB and were not imported: " + ", ".join(oversized_icons[:50])})
    if not cards:
        _warn(warnings, "docker_panel.empty_cards", "The Docker-Panel backup contains no shortcuts.")
    if any(item.get("container_id") for card in cards for item in [card.get("source_metadata", {}).get("docker_panel", {})]):
        _warn(warnings, "docker_panel.container_rebind_required", "Container IDs belong to the source Docker engine and are not copied; container cards retain source identity metadata and must be rebound to target containers.")

    integrations = []
    private_credentials: dict[str, list[dict]] = {"integrations": [], "lucky": []}
    for item in data.get("integrations", [])[:500]:
        if not isinstance(item, dict):
            continue
        kind = _str(item.get("type"), "integration.type", 80)
        image_evidence = any(str(card.get("image") or "").casefold().find("moviepilot-v3") >= 0
                             for group in raw_groups for card in (group.get("shortcuts") or []) if isinstance(card, dict))
        mapping = {"qnap": "qnap_qts_api", "emby": "emby", "transmission": "transmission", "qbittorrent": "qbittorrent",
                   "jellyfin": "jellyfin", "plex": "plex", "nextemby": "nextemby", "novaemby": "novaemby",
                   "clouddrive2": "clouddrive2", "clouddrive": "clouddrive2", "cd2": "clouddrive2", "nezha": "nezha",
                   "openlist": "openlist", "alist": "openlist", "synology": "synology_dsm", "dsm": "synology_dsm"}
        if kind == "moviepilot" and image_evidence:
            mapping[kind] = "moviepilot_v3"
        credential_fields = [key for key in ("username", "password", "apiKey", "token", "secret") if item.get(key) not in (None, "")]
        secrets = {}
        for key, target in (("username", "username"), ("password", "password"), ("apiKey", "api_key"), ("token", "token")):
            raw_value = item.get(key)
            if isinstance(raw_value, str) and raw_value and len(raw_value) <= 4096:
                secrets[target] = raw_value
        integrations.append({
            "source_id": _str(item.get("id"), "integration.id", 160),
            "type": kind, "name": _str(item.get("name"), "integration.name", 120),
            "base_url": _safe_url(item.get("baseUrl"), "integration.baseUrl", warnings),
            "external_url": _safe_url(item.get("externalUrl"), "integration.externalUrl", warnings),
            "source_base_url": _scrub(item.get("baseUrl")),
            "source_external_url": _scrub(item.get("externalUrl")),
            "enabled": _bool(item.get("enabled"), "integration.enabled", True),
            "provider_suggestion": mapping.get(kind), "credentials_present": bool(credential_fields),
            "credential_fields": credential_fields,
        })
        entry = integrations[-1]
        if secrets and entry["provider_suggestion"] and entry["base_url"] and entry["source_id"]:
            private_credentials["integrations"].append({
                "source_id": entry["source_id"], "provider_id": entry["provider_suggestion"],
                "name": entry["name"] or kind, "base_url": entry["base_url"], "enabled": entry["enabled"],
                "credentials": secrets,
            })
    if integrations:
        _warn(warnings, "docker_panel.integration_reconnect_required", "The backup has integrations with accounts or API keys. Tick 'also import accounts and keys' to create them in the Integration Center; otherwise only their names and addresses are kept.")

    notifications = []
    for item in data.get("notifications", [])[:200]:
        if not isinstance(item, dict):
            continue
        rules = item.get("rules") if isinstance(item.get("rules"), list) else []
        notifications.append({"source_id": _str(item.get("id"), "notification.id", 160),
                              "type": _str(item.get("type"), "notification.type", 80),
                              "enabled": _bool(item.get("enabled"), "notification.enabled", False),
                              "rule_count": min(len(rules), 500), "rules": _scrub(rules)})
    if notifications:
        _warn(warnings, "docker_panel.notification_reconnect_required", "Notification channel credentials and recipients were not imported; configure Telegram/WeCom channels again in QNAP Monitoring.")

    lucky = []
    for item in data.get("luckyIntegrations", [])[:200]:
        if not isinstance(item, dict):
            continue
        lucky.append({"source_id": _str(item.get("id"), "lucky.id", 160),
                      "name": _str(item.get("name"), "lucky.name", 120),
                      "base_url": _safe_url(item.get("baseUrl"), "lucky.baseUrl", warnings),
                      "source_base_url": _scrub(item.get("baseUrl")),
                      "enabled": _bool(item.get("enabled"), "lucky.enabled", False),
                      "token_configured": bool(item.get("openToken"))})
        token = item.get("openToken")
        if isinstance(token, str) and token and len(token) <= 4096 and lucky[-1]["base_url"]:
            private_credentials["lucky"].append({"source_id": lucky[-1]["source_id"], "base_url": lucky[-1]["base_url"],
                                                 "enabled": lucky[-1]["enabled"], "token": token})
    if lucky:
        _warn(warnings, "docker_panel.lucky_reconnect_required", "The backup has a Lucky connection. Tick 'also import accounts and keys' to use it for external addresses; otherwise enter the Lucky OpenToken again.")

    nodes = []
    for item in data.get("nodes", [])[:200]:
        if not isinstance(item, dict):
            continue
        nodes.append(_scrub({key: item.get(key) for key in ("id", "name", "kind", "status", "hostname", "platform", "architecture", "dockerVersion", "agentVersion", "connectionSecurity", "internalBaseUrl", "externalBaseUrl", "isPinned") if key in item}))
    if nodes:
        _warn(warnings, "docker_panel.nodes_not_imported", "Source Docker-Panel nodes are recorded for reference. The target local node is retained and remote nodes must be registered through SSH/Agent rather than copying source node IDs.")

    settings = data.get("settings", {})
    if not isinstance(settings, dict):
        _fail("docker_panel.invalid_settings", "The Docker-Panel settings section must be an object")
    settings_safe = _scrub(settings)
    if len(json.dumps(settings_safe, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > MAX_SETTINGS_BYTES:
        _fail("docker_panel.settings_limit", "The sanitized Docker-Panel settings exceed the migration profile size limit")
    background_paths = {key: settings_safe.get(key) for key in ("backgroundUrl", "mobileBackgroundUrl") if settings_safe.get(key)}
    for key, path in background_paths.items():
        normalized = str(path).removeprefix("/uploads/")
        if normalized not in upload_map:
            _warn(warnings, "docker_panel.background_missing", "A configured background image was not present in the backup's uploads section.")
    if settings_safe:
        _warn(warnings, "docker_panel.appearance_saved", "The page title, slogan, wallpapers and card style were saved; apply them under Home settings → Appearance.")

    source_namespace = NAMESPACE
    source_profile = {
        "source_app": "Docker-Panel", "source_version": version, "schema_version": 4,
        "settings": settings_safe,
        "metadata": {
            "exported_at": _str(value.get("exportedAt"), "exportedAt", 100),
            "groups": group_metadata, "integrations": integrations, "notifications": notifications, "lucky_integrations": lucky,
            "nodes": nodes, "agent_credentials_count": len(data.get("agentCredentials", [])) if isinstance(data.get("agentCredentials", []), list) else 0,
            "card_type_counts": card_types,
            "settings_count": len(settings_safe),
        },
        "summary": {
            "groups": len(groups), "cards": len(cards), "icons": len(icons),
            "integrations": len(integrations), "integrations_requiring_reconnect": sum(1 for item in integrations if item["credentials_present"]),
            "notifications": len(notifications), "lucky_integrations": len(lucky), "nodes": len(nodes),
            "background_assets": len(source_assets), "agent_credentials": len(data.get("agentCredentials", [])) if isinstance(data.get("agentCredentials", []), list) else 0,
        },
    }
    source_profile["summary"]["credentials_available"] = len(private_credentials["integrations"]) + len(private_credentials["lucky"])
    return {
        "source_namespace": source_namespace, "identifier_kind": "source",
        "groups": groups, "cards": cards, "icons": list(icons.values()),
        "source_profile": source_profile, "source_assets": source_assets,
        "private_credentials": private_credentials,
    }
