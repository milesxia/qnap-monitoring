"""Bounded, content-based import readers; parsing never writes live panel data.

Sun-Panel interoperability is based on the public configuration-schema-v1
implementation at commit 59831cedac62d5388cd5c547aaa078a179b811a8.
The application's release number is deliberately not used as a format detector.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import io
import json
import math
import re
import stat
import unicodedata
import zipfile
import zlib
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import urlsplit

from .common import SecurityError, json_bytes, normalized_url


MAX_UPLOAD = 20 * 1024 * 1024
MAX_ARCHIVE_TOTAL = 64 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 512
MAX_ARCHIVE_RATIO = 100
MAX_GROUPS = 512
MAX_CARDS = 5000
MAX_ICONS = 256
MAX_ICON_BYTES = 512 * 1024
MAX_ICON_TOTAL = 12 * 1024 * 1024
MAX_JSON_NODES = 100000
MAX_JSON_DEPTH = 32
_SOURCE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:@-]{0,159}\Z")
_NAMESPACE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:@-]{0,127}\Z")
_ICON_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,511}\Z")
_BUILTIN_REF = re.compile(r"builtin:[A-Za-z0-9][A-Za-z0-9_.-]{0,159}\Z")
_ICONIFY = re.compile(r"[a-z0-9-]+:[a-z0-9-]+\Z")
_MIME_TYPES = frozenset({"image/png", "image/jpeg", "image/webp", "image/svg+xml", "image/x-icon"})
_ARCHIVE_SUFFIXES = (".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar", ".zst", ".jar", ".war")
_ARCHIVE_MAGICS = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08", b"\x1f\x8b", b"7z\xbc\xaf\x27\x1c", b"Rar!", b"BZh", b"\xfd7zXZ\x00")


def _fail(code: str, message: str) -> None:
    raise SecurityError(code, message)


def _text(value: Any, name: str, limit: int, *, empty: bool = True, multiline: bool = False) -> str:
    if not isinstance(value, str) or len(value) > limit:
        _fail("import.invalid_field", f"{name} 必须是长度不超过 {limit} 的字符串。")
    if any((ord(char) < 32 and not (multiline and char in "\n\r\t")) or ord(char) == 127 or 0xD800 <= ord(char) <= 0xDFFF for char in value):
        _fail("import.invalid_field", f"{name} 包含不支持的控制字符。")
    if not empty and not value.strip():
        _fail("import.invalid_field", f"{name} 不能为空。")
    return value


def _integer(value: Any, name: str, default: int = 0) -> int:
    if value is None:
        return default
    if type(value) is not int or not -1000000000 <= value <= 1000000000:
        _fail("import.invalid_field", f"{name} 必须是范围内的整数。")
    return value


def _boolean(value: Any, name: str, default: bool = False) -> bool:
    if value is None:
        return default
    if type(value) is not bool:
        _fail("import.invalid_field", f"{name} 必须是布尔值。")
    return value


def _array(value: Any, name: str, maximum: int) -> list:
    if not isinstance(value, list) or len(value) > maximum:
        _fail("import.invalid_field", f"{name} 必须是最多 {maximum} 项的数组。")
    return value


def _mapping(value: Any, name: str) -> dict:
    if not isinstance(value, dict):
        _fail("import.invalid_field", f"{name} 必须是对象。")
    return value


def _source_id(value: Any, name: str) -> str:
    value = _text(value, name, 160, empty=False)
    if not _SOURCE_ID.fullmatch(value):
        _fail("import.invalid_identifier", f"{name} 的标识格式不受支持。")
    return value


def _url(value: Any, name: str) -> str:
    if value is None:
        return ""
    value = _text(value, name, 2048)
    if not value:
        return ""
    return normalized_url(value)


def _warn(warnings: list[dict], code: str, message: str) -> None:
    # One warning per class, so repeated malformed descriptors cannot inflate
    # response size or bury actionable information in thousands of messages.
    if not any(warning["code"] == code for warning in warnings):
        warnings.append({"code": code, "message": message})


def _unique_object(pairs: list[tuple[str, Any]]) -> dict:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            _fail("import.duplicate_json_key", "JSON 包含重复键，无法确定其含义。")
        result[key] = value
    return result


def _nonfinite(_: str) -> None:
    _fail("import.nonfinite_number", "JSON 中不接受 NaN 或 Infinity。")


def _read_json(raw: bytes) -> Any:
    try:
        value = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_object, parse_constant=_nonfinite)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError, ValueError, OverflowError) as exc:
        # SecurityError may derive from ValueError in a consuming application;
        # preserve the explicit import error instead of hiding it as malformed.
        if isinstance(exc, SecurityError):
            raise
        raise SecurityError("import.invalid_json", "文件必须包含有效的 UTF-8 JSON。") from None
    pending = [(value, 0)]
    count = 0
    while pending:
        item, depth = pending.pop()
        count += 1
        if depth > MAX_JSON_DEPTH or count > MAX_JSON_NODES:
            _fail("import.json_limit", "JSON 的层级或字段数量超过导入上限。")
        if isinstance(item, dict):
            if len(item) > 10000:
                _fail("import.json_limit", "JSON 对象字段数量超过导入上限。")
            for key, child in item.items():
                _text(key, "JSON key", 256)
                pending.append((child, depth + 1))
        elif isinstance(item, list):
            if len(item) > 10000:
                _fail("import.json_limit", "JSON 数组长度超过导入上限。")
            pending.extend((child, depth + 1) for child in item)
        elif isinstance(item, str) and any(0xD800 <= ord(char) <= 0xDFFF for char in item):
            _fail("import.invalid_unicode", "JSON 包含不完整的 Unicode 字符。")
        elif isinstance(item, float) and not math.isfinite(item):
            _fail("import.nonfinite_number", "JSON 中不接受超过范围的浮点数。")
    return value


def _derived_id(prefix: str, value: Any) -> str:
    return prefix + hashlib.sha256(json_bytes(value)).hexdigest()[:40]


def _name_key(value: str) -> str:
    return unicodedata.normalize("NFKC", value).strip().casefold()


def _layout(value: Any, name: str) -> dict:
    value = _mapping(value, name)
    # T05 stores opaque layout dictionaries. Preserve their data without
    # inventing the future T08 vocabulary or interpreting embedded content.
    # A layout is never an appropriate transport for service credentials.
    if len(json_bytes(value)) > 8192:
        _fail("import.layout_limit", f"{name} 超过 8192 字节。")
    pending = [(value, 0)]
    nodes = 0
    while pending:
        item, depth = pending.pop()
        nodes += 1
        if depth > 16 or nodes > 2048:
            _fail("import.layout_limit", f"{name} 的层级或字段数量超过上限。")
        if isinstance(item, dict):
            for key, child in item.items():
                _text(key, "layout key", 128)
                normalized_key = re.sub(r"[^a-z0-9]", "", key.casefold())
                if any(word in normalized_key for word in ("password", "passwd", "secret", "token", "credential", "authorization", "privatekey", "apikey", "cookie", "sessionid")) or normalized_key in {"pwd", "sid", "auth"}:
                    _fail("import.layout_sensitive_field", f"{name} 包含凭据字段，请改用服务凭据配置。")
                pending.append((child, depth + 1))
        elif isinstance(item, list):
            pending.extend((child, depth + 1) for child in item)
        elif isinstance(item, str):
            _text(item, "layout text", 8192, multiline=True)
        elif item is not None and not isinstance(item, (bool, int, float)):
            _fail("import.invalid_layout", f"{name} 必须只包含 JSON 数据。")
    return value


def _canonical_document(value: dict, warnings: list[dict]) -> dict:
    if type(value.get("schema_version")) is not int or value["schema_version"] != 1:
        _fail("import.unsupported_schema", "QNAP 导航文件的 schema_version 不受支持。")
    namespace = _text(value.get("source_namespace"), "source_namespace", 128, empty=False)
    if not _NAMESPACE.fullmatch(namespace):
        _fail("import.invalid_namespace", "source_namespace 必须是稳定的来源标识。")
    groups = []
    group_ids: set[str] = set()
    for item in _array(value.get("groups", []), "groups", MAX_GROUPS):
        item = _mapping(item, "group")
        source_id = _source_id(item.get("source_id"), "group.source_id")
        if source_id in group_ids:
            _fail("import.duplicate_source_id", "同一个来源内存在重复分组标识。")
        group_ids.add(source_id)
        groups.append({"source_id": source_id, "name": _text(item.get("name"), "group.name", 64, empty=False), "sort_order": _integer(item.get("sort_order"), "group.sort_order")})
    icons = []
    icon_ids: set[str] = set()
    icon_total = 0
    for item in _array(value.get("icons", []), "icons", MAX_ICONS):
        item = _mapping(item, "icon")
        icon_ref = _text(item.get("icon_ref"), "icon.icon_ref", 512, empty=False)
        if not _ICON_ID.fullmatch(icon_ref) or icon_ref.startswith("builtin:") or icon_ref in icon_ids:
            _fail("import.invalid_icon_ref", "内嵌图标标识无效或重复。")
        mime_type = _text(item.get("mime_type"), "icon.mime_type", 64)
        if mime_type not in _MIME_TYPES:
            _fail("import.unsupported_image", "内嵌图标的媒体类型不受支持。")
        content = _text(item.get("content_base64"), "icon.content_base64", ((MAX_ICON_BYTES + 2) // 3) * 4)
        try:
            decoded = base64.b64decode(content, validate=True)
        except (binascii.Error, ValueError):
            _fail("import.invalid_base64", "内嵌图标不是有效的 Base64 数据。")
        if not decoded or len(decoded) > MAX_ICON_BYTES:
            _fail("import.icon_limit", "单个内嵌图标超过大小上限或为空。")
        icon_total += len(decoded)
        if icon_total > MAX_ICON_TOTAL:
            _fail("import.icon_limit", "内嵌图标总大小超过导入上限。")
        # MIME declarations are not treated as proof of image content. The
        # commit bridge must pass decoded bytes through T05's image sanitizer.
        icon_ids.add(icon_ref)
        icons.append({"icon_ref": icon_ref, "mime_type": mime_type, "content_base64": base64.b64encode(decoded).decode("ascii")})
    cards = []
    card_ids: set[str] = set()
    for item in _array(value.get("cards", []), "cards", MAX_CARDS):
        item = _mapping(item, "card")
        source_id = _source_id(item.get("source_id"), "card.source_id")
        if source_id in card_ids:
            _fail("import.duplicate_source_id", "同一个来源内存在重复卡片标识。")
        card_ids.add(source_id)
        group_id = item.get("group_source_id")
        if group_id is not None:
            group_id = _source_id(group_id, "card.group_source_id")
            if group_id not in group_ids:
                _fail("import.missing_group", "卡片引用的分组不存在。")
        icon_ref = item.get("icon_ref")
        if icon_ref is not None and icon_ref != "":
            icon_ref = _text(icon_ref, "card.icon_ref", 512)
            if urlsplit(icon_ref).scheme.lower() in ("http", "https"):
                icon_ref = _url(icon_ref, "card.icon_ref")
            elif _BUILTIN_REF.fullmatch(icon_ref):
                # Existence is checked against the installed T05 catalog by
                # the commit bridge; this parser checks the reference shape.
                pass
            elif icon_ref not in icon_ids:
                _fail("import.missing_icon", "卡片引用的内嵌图标不存在。")
        else:
            icon_ref = None
        card = {
            "source_id": source_id,
            "title": _text(item.get("title"), "card.title", 120, empty=False),
            "group_source_id": group_id,
            "internal_url": _url(item.get("internal_url", ""), "card.internal_url"),
            "external_url": _url(item.get("external_url", ""), "card.external_url"),
            "icon_ref": icon_ref,
            "sort_order": _integer(item.get("sort_order"), "card.sort_order"),
            "hidden": _boolean(item.get("hidden"), "card.hidden"),
        }
        if "description" in item:
            card["description"] = _text(item["description"], "card.description", 2000, multiline=True)
        for key in ("desktop_layout", "mobile_layout"):
            if key in item and item[key] is not None:
                card[key] = _layout(item[key], f"card.{key}")
        cards.append(card)
    if not cards:
        _warn(warnings, "import.empty_cards", "该文件没有可导入的导航卡片。")
    return {"source_namespace": namespace, "identifier_kind": "source", "groups": groups, "cards": cards, "icons": icons}


def _sun_icon(icon: Any, warnings: list[dict]) -> tuple[str | None, dict]:
    if icon is None:
        return None, {}
    icon = _mapping(icon, "Sun-Panel icon")
    item_type = _integer(icon.get("itemType"), "icon.itemType")
    src = _text(icon.get("src", ""), "icon.src", 512)
    text = _text(icon.get("text", ""), "icon.text", 200)
    background = _text(icon.get("backgroundColor", ""), "icon.backgroundColor", 64)
    metadata = {"item_type": item_type, "text": text, "background_color": background}
    if item_type == 2:
        if not src:
            return None, metadata
        scheme = urlsplit(src).scheme.lower()
        if scheme in ("http", "https"):
            return _url(src, "icon.src"), metadata
        if scheme:
            _fail("import.unsafe_icon_url", "图标 URL 只支持 HTTP(S)，不能导入脚本、文件或内嵌数据地址。")
        metadata["unresolved_source_path"] = src
        _warn(warnings, "sunpanel.relative_icon_needs_assets", "V1 JSON 不包含上传图标文件；相对图标路径保留为待补充资源信息。")
    elif item_type == 1:
        _warn(warnings, "sunpanel.text_icon_metadata", "文字图标保留为来源描述；本批次未将它伪装成图片资源。")
    elif item_type == 3:
        if src and not _ICONIFY.fullmatch(src):
            _fail("import.invalid_online_icon", "在线图标库标识的格式不受支持。")
        metadata["online_icon_name"] = src
        _warn(warnings, "sunpanel.online_icon_metadata", "在线图标库标识已保留，需由图标模块映射到实际资源。")
    else:
        _warn(warnings, "sunpanel.unsupported_icon_type", "文件中存在尚未适配的图标类型，已保留类型信息。")
    return None, metadata


def _sunpanel_document(value: dict, warnings: list[dict]) -> dict:
    for key in ("exportTime", "appVersion", "md5"):
        if key not in value:
            _fail("import.invalid_sunpanel", "Sun-Panel 配置文件缺少格式标识字段。")
    app_version = _text(value["appVersion"], "appVersion", 100)
    _text(value["exportTime"], "exportTime", 100)
    checksum = _text(value["md5"], "md5", 32)
    if checksum and not re.fullmatch(r"[0-9a-fA-F]{32}", checksum):
        _fail("import.invalid_sunpanel", "Sun-Panel 配置的 md5 字段格式不受支持。")
    _warn(warnings, "sunpanel.derived_identifiers", "源配置未导出卡片稳定 ID；本批次使用分组、名称与标准化地址衍生标识，并在预览阶段处理歧义。")
    _warn(warnings, "sunpanel.checksum_informational", "来源 MD5 仅作原始元数据；导入批次以实际文件 SHA-256 记录来源指纹。")
    groups: list[dict] = []
    cards: list[dict] = []
    groups_by_id: dict[str, dict] = {}
    card_variants: dict[str, dict[bytes, dict]] = {}
    total = 0
    for group in _array(value.get("icons", []), "icons", MAX_GROUPS):
        group = _mapping(group, "Sun-Panel group")
        title = _text(group.get("title"), "group.title", 64, empty=False)
        group_id = _derived_id("g-", _name_key(title))
        group_order = _integer(group.get("sort"), "group.sort", 99999)
        normalized_group = {"source_id": group_id, "name": title, "sort_order": group_order}
        if group_id not in groups_by_id:
            groups_by_id[group_id] = normalized_group
            groups.append(normalized_group)
        else:
            # A single source's identically named groups are coalesced with a
            # deterministic order rather than whichever file happened first.
            previous = groups_by_id[group_id]
            previous["sort_order"] = min(previous["sort_order"], group_order)
            previous["name"] = min(previous["name"], title)
            _warn(warnings, "sunpanel.duplicate_groups", "同名来源分组已归并，卡片在统一预览中继续去重。")
        for item in _array(group.get("children"), "group.children", MAX_CARDS):
            total += 1
            if total > MAX_CARDS:
                _fail("import.card_limit", "卡片总数超过导入上限。")
            item = _mapping(item, "Sun-Panel card")
            card_title = _text(item.get("title"), "card.title", 120, empty=False)
            external = _url(item.get("url", ""), "card.url")
            internal = _url(item.get("lanUrl", ""), "card.lanUrl")
            icon_ref, icon_metadata = _sun_icon(item.get("icon"), warnings)
            source_id = _derived_id("c-", [group_id, _name_key(card_title), internal, external])
            source_metadata: dict[str, Any] = {"sunpanel_icon": icon_metadata, "source_app_version": app_version}
            if "openMethod" in item:
                source_metadata["open_method"] = _integer(item["openMethod"], "card.openMethod")
            if "cardType" in item:
                source_metadata["card_type"] = _integer(item["cardType"], "card.cardType")
            if item.get("expandParam"):
                _warn(warnings, "sunpanel.service_binding_omitted", "来源扩展参数与容器绑定需要独立映射，本批次只导入导航信息。")
            if "backgroundColor" in item:
                source_metadata["background_color"] = _text(item["backgroundColor"], "card.backgroundColor", 64)
            card = {
                "source_id": source_id,
                "title": card_title,
                "group_source_id": group_id,
                "internal_url": internal,
                "external_url": external,
                "icon_ref": icon_ref,
                "description": _text(item.get("description", ""), "card.description", 2000, multiline=True),
                "sort_order": _integer(item.get("sort"), "card.sort", 99999),
                "hidden": False,
                "source_metadata": source_metadata,
            }
            variants = card_variants.setdefault(source_id, {})
            semantic_bytes = json_bytes(card)
            if semantic_bytes in variants:
                _warn(warnings, "sunpanel.identical_duplicates", "来源中的完全相同卡片已归并。")
            else:
                variants[semantic_bytes] = card
    for source_id, variants in sorted(card_variants.items()):
        if len(variants) > 1:
            _warn(warnings, "sunpanel.card_variants", "相同服务包含不同卡片字段，已保留为冲突候选。")
        for semantic_bytes, card in sorted(variants.items()):
            if len(variants) > 1:
                # All variants get a content suffix; array order never decides
                # which conflicting card retains an unsuffixed source ID.
                card["source_id"] = source_id + "-" + hashlib.sha256(semantic_bytes).hexdigest()[:12]
            cards.append(card)
    groups.sort(key=lambda item: (item["sort_order"], item["source_id"]))
    cards.sort(key=lambda item: (item["group_source_id"], item["sort_order"], item["source_id"]))
    if not cards:
        _warn(warnings, "import.empty_cards", "该文件没有可导入的导航卡片。")
    return {"source_namespace": "sun-panel.config.v1", "identifier_kind": "derived", "groups": groups, "cards": cards, "icons": []}


def _zip_members(raw: bytes) -> list[tuple[str, bytes]]:
    if not raw.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
        _fail("import.invalid_zip", "ZIP 文件签名无效。")
    if len(raw) > MAX_UPLOAD:
        _fail("import.upload_limit", "单个上传文件超过 20 MiB。")
    members: list[tuple[str, bytes]] = []
    try:
        with zipfile.ZipFile(io.BytesIO(raw), "r") as archive:
            infos = archive.infolist()
            if len(infos) > MAX_ARCHIVE_ENTRIES:
                _fail("import.archive_limit", "ZIP 条目数量超过 512。")
            total = 0
            seen: set[str] = set()
            seen_files: set[str] = set()
            for info in infos:
                name = info.filename
                if info.orig_filename != name:
                    _fail("import.archive_path", "ZIP 路径包含被截断的字符。")
                _text(name, "ZIP entry", 512, empty=False)
                path = PurePosixPath(name)
                parts = name.rstrip("/").split("/")
                if "\\" in name or name.startswith("/") or name.endswith("//") or any(part in ("", ".", "..") or ":" in part for part in parts) or path.is_absolute():
                    _fail("import.archive_path", "ZIP 包含绝对路径、路径穿越或 Windows 路径。")
                canonical_name = unicodedata.normalize("NFC", name.rstrip("/")).casefold()
                if canonical_name in seen:
                    _fail("import.archive_duplicate", "ZIP 包含重复路径或大小写冲突路径。")
                canonical_parts = canonical_name.split("/")
                if any("/".join(canonical_parts[:index]) in seen_files for index in range(1, len(canonical_parts))):
                    _fail("import.archive_path_collision", "ZIP 中的文件被重复用作父目录。")
                if not info.is_dir():
                    if any(existing.startswith(canonical_name + "/") for existing in seen):
                        _fail("import.archive_path_collision", "ZIP 中文件路径与子目录路径冲突。")
                    seen_files.add(canonical_name)
                seen.add(canonical_name)
                if info.flag_bits & (0x1 | 0x40):
                    _fail("import.encrypted_zip", "不接受 ZIP 自带的加密条目。")
                file_type = stat.S_IFMT(info.external_attr >> 16)
                if file_type not in (0, stat.S_IFREG, stat.S_IFDIR):
                    _fail("import.archive_special_file", "ZIP 包含符号链接或特殊文件。")
                if file_type == stat.S_IFDIR and not info.is_dir():
                    _fail("import.archive_special_file", "ZIP 目录类型与路径标识不一致。")
                if file_type == stat.S_IFREG and info.is_dir():
                    _fail("import.archive_special_file", "ZIP 文件类型与目录标识不一致。")
                if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    _fail("import.archive_compression", "ZIP 使用了尚未支持的压缩算法。")
                if info.file_size < 0 or info.file_size > MAX_UPLOAD or info.compress_size < 0:
                    _fail("import.archive_limit", "ZIP 单条目大小超过上限。")
                if info.is_dir():
                    if info.file_size:
                        _fail("import.archive_directory_data", "ZIP 目录条目不能包含文件数据。")
                    continue
                total += info.file_size
                if total > MAX_ARCHIVE_TOTAL:
                    _fail("import.archive_limit", "ZIP 解压后总大小超过 64 MiB。")
                if info.file_size > MAX_ARCHIVE_RATIO * max(1, info.compress_size):
                    _fail("import.archive_ratio", "ZIP 条目压缩比超过 100。")
                if name.casefold().endswith(_ARCHIVE_SUFFIXES):
                    _fail("import.nested_archive", "ZIP 中不接受嵌套压缩文件。")
                with archive.open(info, "r") as handle:
                    data = handle.read(MAX_UPLOAD + 1)
                if len(data) != info.file_size or len(data) > MAX_UPLOAD:
                    _fail("import.archive_size_mismatch", "ZIP 条目实际大小与声明不一致。")
                if data.startswith(_ARCHIVE_MAGICS) or (len(data) > 262 and data[257:262] == b"ustar"):
                    _fail("import.nested_archive", "ZIP 条目内容是嵌套压缩文件。")
                members.append((name, data))
    except SecurityError:
        raise
    except (zipfile.BadZipFile, zipfile.LargeZipFile, RuntimeError, OSError, EOFError, NotImplementedError, ValueError, zlib.error):
        raise SecurityError("import.invalid_zip", "ZIP 无法安全读取，文件可能损坏或使用了不支持的特性。") from None
    return members


def inspect_zip(raw: bytes) -> dict:
    """Return a bounded inventory; no archive member is extracted to disk."""
    if not isinstance(raw, bytes):
        _fail("import.invalid_upload", "上传内容必须是文件字节。")
    members = _zip_members(raw)
    return {"entries": [{"path": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()} for name, data in members], "total_size": sum(len(data) for _, data in members)}


SUPPORTED_SOURCES = ("支持的来源：Sun-Panel 配置 JSON、Docker-Panel 备份、Homepage 的 services.yaml / bookmarks.yaml、"
                     "Dashy 的 conf.yml、Homarr 旧版导出 JSON、Heimdall 导出 JSON 或 app.sqlite、Flame 的 db.sqlite，"
                     "以及 QNAP Monitoring 自己导出的导航 JSON。")


def parse_upload(filename: str, raw: bytes) -> dict:
    """Parse one file into documents for a later multi-file preview.

    Recognition is based on explicit in-file schema markers. A filename,
    SQLite filename, or a generic list of containers is never enough to infer
    Docker-Panel or a particular Sun-Panel release.
    """
    _text(filename, "filename", 255, empty=False)
    if not isinstance(raw, bytes) or not raw:
        _fail("import.invalid_upload", "上传文件不能为空。")
    if len(raw) > MAX_UPLOAD:
        _fail("import.upload_limit", "单个上传文件超过 20 MiB。")
    warnings: list[dict] = []
    if raw.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
        inventory = inspect_zip(raw)
        return {
            "format": "archive.zip",
            "supported": False,
            "documents": [],
            "warnings": warnings,
            "unsupported_reason": "ZIP 已完成安全读取，但尚无该来源的完整导出结构依据。Sun-Panel V2 分享/完整备份与 Docker-Panel v2.3.0 需对应版本的真实样本；不能按文件名或 database.db 推断兼容。",
            "archive_inventory": inventory,
        }
    from .dashboards import SQLITE_MAGIC, parse_json_value, parse_sqlite, parse_yaml
    if raw.startswith(SQLITE_MAGIC):
        return parse_sqlite(raw, warnings)
    if not raw.lstrip(b"\xef\xbb\xbf \r\n\t").startswith((b"{", b"[")):
        parsed = parse_yaml(raw, warnings)
        if parsed is not None:
            return parsed
        return {"format": "unknown", "supported": False, "documents": [], "warnings": warnings, "unsupported_reason": "未识别到受支持的导航配置内容。" + SUPPORTED_SOURCES}
    value = _read_json(raw)
    if isinstance(value, dict) and value.get("app") == "Docker-Panel":
        from .docker_panel import parse_docker_panel
        parsed = parse_docker_panel(value, warnings)
        if parsed.get("unsupported"):
            return {"format": "docker-panel.backup", "supported": False, "documents": [],
                    "warnings": warnings, "unsupported_reason": parsed.get("reason", "Unsupported Docker-Panel schema")}
        return {"format": "docker-panel.backup.schema4", "supported": True,
                "documents": [parsed], "warnings": warnings}
    if isinstance(value, dict) and value.get("format") == "qnap-monitoring.navigation":
        document = _canonical_document(value, warnings)
        return {"format": "qnap-monitoring.navigation.v1", "supported": True, "documents": [document], "warnings": warnings}
    if isinstance(value, dict) and value.get("appName") == "Sun-Panel-Config":
        if type(value.get("version")) is not int or value["version"] != 1:
            return {"format": "sun-panel.config", "supported": False, "documents": [], "warnings": warnings, "unsupported_reason": "已识别 Sun-Panel 配置标识，但其配置结构版本尚未适配。"}
        document = _sunpanel_document(value, warnings)
        return {"format": "sun-panel.config.v1", "supported": True, "documents": [document], "warnings": warnings}
    parsed = parse_json_value(value, warnings)
    if parsed is not None:
        return parsed
    return {
        "format": "unknown.json",
        "supported": False,
        "documents": [],
        "warnings": warnings,
        "unsupported_reason": "这个 JSON 文件不是已知的导航配置格式。" + SUPPORTED_SOURCES,
    }
