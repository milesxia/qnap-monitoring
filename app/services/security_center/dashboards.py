"""Navigation imports from other self-hosted dashboards.

Supported sources and the files they are read from:

* Homepage: ``services.yaml`` and ``bookmarks.yaml`` (nested service groups too)
* Dashy: ``conf.yml`` (sections and their items)
* Homarr: the legacy JSON board export (v0.x), which Homarr 1.x also imports
* Heimdall: the item export JSON, or the ``app.sqlite`` database
* Flame: the ``db.sqlite`` database (apps, bookmark categories, bookmarks)

Only navigation data is read: group and service names, addresses,
descriptions and icon names. Widget, integration and status-check settings,
which these dashboards use to hold API keys and passwords, are never read.
One unusable field (a non-HTTP link, an over-long text) only drops that
field with a warning instead of failing the whole file.
"""
from __future__ import annotations

import functools
import hashlib
import json
import re
import sqlite3
import tempfile
import unicodedata
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlsplit

import yaml

from .common import SecurityError, json_bytes, normalized_url

MAX_GROUPS = 512
MAX_CARDS = 5000
MAX_VISITS = 100000
MAX_DEPTH = 6
MAX_ROWS = 20000
CATALOG = Path(__file__).resolve().parents[2] / "assets" / "navigation-icons" / "catalog.json"
_PRIVATE_HOST = re.compile(r"^(10\.|127\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|169\.254\.)")
_ICON_PREFIXES = ("fas fa-", "fab fa-", "far fa-", "fa-", "hl-", "si-", "mdi-", "sh-", "di-")
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}\Z")
SQLITE_MAGIC = b"SQLite format 3\x00"


def _warn(warnings: list[dict], code: str, message: str) -> None:
    if not any(item["code"] == code for item in warnings):
        warnings.append({"code": code, "message": message})


def _clean(value: Any, limit: int, *, multiline: bool = False) -> str:
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, (int, float)):
        value = str(value)
    if not isinstance(value, str):
        return ""
    value = unicodedata.normalize("NFC", value)
    value = "".join(ch for ch in value if not ((ord(ch) < 32 and not (multiline and ch in "\n\t")) or ord(ch) == 127 or 0xD800 <= ord(ch) <= 0xDFFF))
    return value.strip()[:limit]


def _icon_key(value: str) -> str:
    key = unicodedata.normalize("NFKC", value).strip().lower()
    if "://" in key:
        key = PurePosixPath(urlsplit(key).path).name
    for prefix in _ICON_PREFIXES:
        if key.startswith(prefix):
            key = key[len(prefix):]
            break
    key = re.sub(r"\.(png|svg|webp|jpe?g|ico|gif|avif)$", "", key)
    return re.sub(r"[\s_.]+", "-", key).strip("-")


@functools.lru_cache(maxsize=1)
def builtin_icon_index() -> dict[str, str]:
    """Normalised icon names, slugs and aliases -> built-in icon id."""
    try:
        icons = json.loads(CATALOG.read_text(encoding="utf-8"))["icons"]
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    index: dict[str, str] = {}
    for icon in icons:
        for name in [icon.get("id"), icon.get("slug"), *(icon.get("aliases") or [])]:
            if isinstance(name, str) and _icon_key(name):
                index.setdefault(_icon_key(name), str(icon["id"]))
    return index


def _is_home_network(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return bool(_PRIVATE_HOST.match(host)) or host == "localhost" or host.endswith((".local", ".lan", ".home.arpa", ".internal")) or "." not in host


class _Builder:
    """Collects groups and cards into the canonical import document."""

    def __init__(self, namespace: str, warnings: list[dict]):
        self.namespace = namespace
        self.warnings = warnings
        self.groups: dict[str, dict] = {}
        self.cards: list[dict] = []
        self.visits = 0

    def visit(self) -> None:
        self.visits += 1
        if self.visits > MAX_VISITS:
            raise SecurityError("import.structure_limit", "文件结构过于庞大或包含循环引用，已停止读取。", 413)

    def group(self, name: Any, order: int = 0) -> str | None:
        title = _clean(name, 64)
        if not title:
            return None
        key = unicodedata.normalize("NFKC", title).casefold()
        source_id = "g-" + hashlib.sha256(json_bytes([self.namespace, key])).hexdigest()[:40]
        if source_id not in self.groups:
            if len(self.groups) >= MAX_GROUPS:
                raise SecurityError("import.group_limit", "分组数量超过导入上限。", 413)
            self.groups[source_id] = {"source_id": source_id, "name": title, "sort_order": order}
        return source_id

    def link(self, value: Any) -> str:
        text = _clean(value, 2048)
        if not text:
            return ""
        try:
            return normalized_url(text) or ""
        except SecurityError as exc:
            if exc.code == "secret_in_url":
                _warn(self.warnings, "import.url_secret_removed", "有些地址的参数里带着密钥或令牌，为安全起见这些地址没有导入，请导入后在卡片里补上不含密钥的地址。")
            else:
                _warn(self.warnings, "import.url_skipped", "有些地址不是完整的 http(s) 链接（例如相对路径、环境变量占位或其他协议），已留空。")
            return ""

    def icon(self, raw: Any, title: str) -> tuple[str | None, dict]:
        text = _clean(raw, 512)
        metadata = {"source_icon": text} if text else {}
        index = builtin_icon_index()
        for candidate in (text, title):
            key = _icon_key(candidate) if candidate else ""
            if key and key in index:
                return "builtin:" + index[key], metadata
        if text.lower().startswith(("http://", "https://")):
            try:
                return normalized_url(text), metadata
            except SecurityError:
                pass
        if text:
            _warn(self.warnings, "import.icon_unmatched", "部分图标在内置图标库里找不到对应项，原图标名已记录，导入后可以在卡片里重新选择。")
        return None, metadata

    def card(self, *, title: Any, group: str | None, urls: tuple[Any, ...] = (), internal: Any = None, external: Any = None,
             icon: Any = None, description: Any = None, order: int = 0, metadata: dict | None = None) -> None:
        self.visit()
        name = _clean(title, 120)
        if not name:
            _warn(self.warnings, "import.untitled_skipped", "有些条目没有名称，已跳过。")
            return
        if len(self.cards) >= MAX_CARDS:
            raise SecurityError("import.card_limit", "卡片总数超过导入上限。", 413)
        internal_url, external_url = self.link(internal), self.link(external)
        for raw in urls:
            url = self.link(raw)
            if not url:
                continue
            if _is_home_network(url) and not internal_url:
                internal_url = url
            elif not external_url:
                external_url = url
        icon_ref, icon_metadata = self.icon(icon, name)
        source_metadata = {**icon_metadata, **(metadata or {})}
        self.cards.append({
            "source_id": "c-" + hashlib.sha256(json_bytes([self.namespace, group, unicodedata.normalize("NFKC", name).casefold(), internal_url, external_url])).hexdigest()[:40],
            "title": name,
            "group_source_id": group,
            "internal_url": internal_url,
            "external_url": external_url,
            "icon_ref": icon_ref,
            "description": _clean(description, 2000, multiline=True),
            "sort_order": order,
            "hidden": False,
            "source_metadata": source_metadata,
        })

    def document(self) -> dict:
        variants: dict[str, dict[bytes, dict]] = {}
        for card in self.cards:
            variants.setdefault(card["source_id"], {}).setdefault(json_bytes(card), card)
        cards = []
        for source_id, found in sorted(variants.items()):
            for raw, card in sorted(found.items()):
                if len(found) > 1:
                    card["source_id"] = source_id + "-" + hashlib.sha256(raw).hexdigest()[:12]
                cards.append(card)
        if len(cards) < len(self.cards):
            _warn(self.warnings, "import.identical_duplicates", "来源中完全相同的条目已合并。")
        if not cards:
            _warn(self.warnings, "import.empty_cards", "这个文件里没有可以导入的服务。")
        groups = sorted(self.groups.values(), key=lambda item: (item["sort_order"], item["source_id"]))
        cards.sort(key=lambda item: (item["group_source_id"] or "", item["sort_order"], item["source_id"]))
        return {"source_namespace": self.namespace, "identifier_kind": "derived", "groups": groups, "cards": cards, "icons": []}


def _result(fmt: str, builder: _Builder, warnings: list[dict]) -> dict:
    return {"format": fmt, "supported": True, "documents": [builder.document()], "warnings": warnings}


def _single_key(entry: Any) -> tuple[str, Any] | None:
    if isinstance(entry, dict) and len(entry) == 1:
        key, value = next(iter(entry.items()))
        if isinstance(key, str):
            return key, value
    return None


# Homepage ---------------------------------------------------------------

def _looks_like_homepage(value: Any) -> bool:
    return isinstance(value, list) and bool(value) and all((pair := _single_key(entry)) and isinstance(pair[1], list) for entry in value)


def _homepage(value: list, warnings: list[dict]) -> dict:
    builder = _Builder("homepage.yaml", warnings)
    kinds: set[str] = set()

    def walk(path: list[str], entries: list, depth: int, order: int) -> None:
        group = builder.group(" / ".join(path), order)
        for index, entry in enumerate(entries):
            builder.visit()
            pair = _single_key(entry)
            if pair is None:
                continue
            name, body = pair
            if isinstance(body, dict):
                kinds.add("services")
                if any(key in body for key in ("widget", "widgets")):
                    _warn(warnings, "homepage.widgets_skipped", "Homepage 的小组件设置（常含 API 密钥）没有导入；需要实时数据的服务可以在“集成”里重新添加。")
                builder.card(title=name, group=group, urls=(body.get("href"),), icon=body.get("icon"),
                             description=body.get("description"), order=index)
            elif isinstance(body, list) and body and all(isinstance(item, dict) and ("href" in item or "abbr" in item) for item in body):
                kinds.add("bookmarks")
                first = body[0]
                builder.card(title=name, group=group, urls=(first.get("href"),), icon=first.get("icon"),
                             description=first.get("description"), order=index,
                             metadata={"abbr": _clean(first.get("abbr"), 8)} if first.get("abbr") else None)
            elif isinstance(body, list) and depth < MAX_DEPTH:
                walk([*path, _clean(name, 40)], body, depth + 1, order * 100 + index)

    for order, entry in enumerate(value):
        name, entries = _single_key(entry)
        walk([_clean(name, 40)], entries, 1, order)
    fmt = "homepage.bookmarks" if kinds == {"bookmarks"} else "homepage.services"
    return _result(fmt, builder, warnings)


# Dashy ------------------------------------------------------------------

def _looks_like_dashy(value: Any) -> bool:
    return isinstance(value, dict) and isinstance(value.get("sections"), list) and all(isinstance(section, dict) for section in value["sections"])


def _dashy(value: dict, warnings: list[dict]) -> dict:
    builder = _Builder("dashy.conf", warnings)
    for order, section in enumerate(value["sections"][:MAX_GROUPS]):
        builder.visit()
        group = builder.group(section.get("name") or f"分组 {order + 1}", order)
        if section.get("widgets"):
            _warn(warnings, "dashy.widgets_skipped", "Dashy 的小组件没有导入，只导入了服务链接。")
        items = section.get("items") if isinstance(section.get("items"), list) else []
        for index, item in enumerate(items):
            builder.visit()
            if not isinstance(item, dict):
                continue
            subitems = item.get("subItems") if isinstance(item.get("subItems"), list) else []
            if subitems:
                _warn(warnings, "dashy.subitems_flattened", "Dashy 的子项目已展开成同一分组里的普通卡片。")
            for position, entry in enumerate([item, *[sub for sub in subitems if isinstance(sub, dict)]]):
                if entry is not item or entry.get("url") or not subitems:
                    builder.card(title=entry.get("title"), group=group, urls=(entry.get("url"),), icon=entry.get("icon"),
                                 description=entry.get("description"), order=index * 100 + position)
    if value.get("pages"):
        _warn(warnings, "dashy.pages_not_followed", "这份配置引用了其他页面文件，那些页面需要单独上传。")
    return _result("dashy.conf", builder, warnings)


# Homarr (legacy JSON board export) ------------------------------------------

def _looks_like_homarr(value: Any) -> bool:
    return (isinstance(value, dict) and isinstance(value.get("apps"), list)
            and ("schemaVersion" in value or "configProperties" in value)
            and ("wrappers" in value or "categories" in value))


def _homarr(value: dict, warnings: list[dict]) -> dict:
    builder = _Builder("homarr.legacy", warnings)
    categories = {}
    for category in value.get("categories") or []:
        if isinstance(category, dict) and isinstance(category.get("id"), str):
            position = category.get("position") if isinstance(category.get("position"), int) else 0
            categories[category["id"]] = builder.group(category.get("name"), position + 10)
    for index, app in enumerate(value["apps"]):
        builder.visit()
        if not isinstance(app, dict):
            continue
        area = app.get("area") if isinstance(app.get("area"), dict) else {}
        properties = area.get("properties") if isinstance(area.get("properties"), dict) else {}
        if area.get("type") == "category":
            group = categories.get(properties.get("id")) or builder.group("应用", 0)
        elif area.get("type") == "sidebar":
            group = builder.group("侧边栏", 999)
        else:
            group = builder.group("应用", 0)
        if isinstance(app.get("integration"), dict) and app["integration"].get("properties"):
            _warn(warnings, "homarr.integrations_skipped", "Homarr 的集成设置（含账号和 API 密钥）没有导入；需要实时数据的服务可以在“集成”里重新添加。")
        behaviour = app.get("behaviour") if isinstance(app.get("behaviour"), dict) else {}
        appearance = app.get("appearance") if isinstance(app.get("appearance"), dict) else {}
        builder.card(title=app.get("name"), group=group, urls=(app.get("url"),), external=behaviour.get("externalUrl"),
                     icon=appearance.get("iconUrl"), description=behaviour.get("tooltipDescription"), order=index)
    if value.get("widgets"):
        _warn(warnings, "homarr.widgets_skipped", "Homarr 的小组件没有导入，只导入了应用链接。")
    return _result("homarr.legacy", builder, warnings)


# Heimdall item export ----------------------------------------------------

def _looks_like_heimdall_export(value: Any) -> bool:
    return (isinstance(value, list) and bool(value) and all(isinstance(item, dict) and "title" in item and "url" in item for item in value)
            and any(key in item for item in value for key in ("colour", "appid", "appdescription")))


def _heimdall_export(value: list, warnings: list[dict]) -> dict:
    builder = _Builder("heimdall.items", warnings)
    for index, item in enumerate(value):
        tags = [tag for tag in item.get("tags") or [] if isinstance(tag, str) and tag.strip()]
        group = builder.group(tags[0] if tags else "Heimdall", 0)
        if len(tags) > 1:
            _warn(warnings, "heimdall.extra_tags", "带有多个标签的条目只放进第一个标签对应的分组。")
        builder.card(title=item.get("title"), group=group, urls=(item.get("url"),), description=item.get("description"),
                     order=index, metadata={"colour": _clean(item.get("colour"), 16)} if item.get("colour") else None)
    return _result("heimdall.items", builder, warnings)


# YAML and JSON entry points ------------------------------------------------

class _BoundedLoader(yaml.SafeLoader):
    """SafeLoader that refuses oversized documents before building them."""

    def __init__(self, stream):
        super().__init__(stream)
        self._nodes = 0

    def compose_node(self, parent, index):
        self._nodes += 1
        if self._nodes > MAX_VISITS:
            raise yaml.YAMLError("too many YAML nodes")
        return super().compose_node(parent, index)


def parse_yaml(raw: bytes, warnings: list[dict]) -> dict | None:
    """Homepage or Dashy YAML; None when the bytes are not one of them."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
    try:
        value = yaml.load(text, Loader=_BoundedLoader)  # noqa: S506 - SafeLoader subclass
    except (yaml.YAMLError, RecursionError, ValueError):
        return None
    if _looks_like_dashy(value):
        return _dashy(value, warnings)
    if _looks_like_homepage(value):
        return _homepage(value, warnings)
    return None


def parse_json_value(value: Any, warnings: list[dict]) -> dict | None:
    """Homarr legacy export or Heimdall item export; None otherwise."""
    if _looks_like_homarr(value):
        return _homarr(value, warnings)
    if _looks_like_heimdall_export(value):
        return _heimdall_export(value, warnings)
    if _looks_like_dashy(value):
        return _dashy(value, warnings)
    return None


# SQLite databases (Flame, Heimdall) ----------------------------------------

def _columns(conn: sqlite3.Connection, table: str) -> dict[str, str]:
    return {row[1].lower(): row[1] for row in conn.execute(f'PRAGMA table_info("{table}")') if _IDENTIFIER.fullmatch(row[1])}


def _rows(conn: sqlite3.Connection, table: str, wanted: list[str]) -> list[dict]:
    columns = _columns(conn, table)
    present = [columns[name] for name in wanted if name in columns]
    if not present:
        return []
    query = "SELECT " + ", ".join(f'"{name}"' for name in present) + f' FROM "{table}" LIMIT {MAX_ROWS + 1}'
    rows = [{key.lower(): value for key, value in zip(present, row)} for row in conn.execute(query)]
    if len(rows) > MAX_ROWS:
        raise SecurityError("import.card_limit", "数据库里的条目超过导入上限。", 413)
    return rows


def _order(row: dict, *keys: str) -> int:
    for key in keys:
        if isinstance(row.get(key), int):
            return row[key]
    return 0


def _flame(conn: sqlite3.Connection, tables: dict[str, str], warnings: list[dict]) -> dict:
    builder = _Builder("flame.db", warnings)
    categories = {}
    if "categories" in tables:
        for row in _rows(conn, tables["categories"], ["id", "name", "orderid"]):
            categories[row.get("id")] = builder.group(row.get("name"), 100 + _order(row, "orderid"))
    if "apps" in tables:
        apps = sorted(_rows(conn, tables["apps"], ["id", "name", "url", "icon", "description", "orderid", "categoryid"]),
                      key=lambda row: (_order(row, "orderid"), _order(row, "id")))
        default = builder.group("应用", 0)
        for index, row in enumerate(apps):
            group = categories.get(row.get("categoryid")) or default
            builder.card(title=row.get("name"), group=group, urls=(row.get("url"),), icon=row.get("icon"),
                         description=row.get("description"), order=index)
    if "bookmarks" in tables:
        bookmarks = sorted(_rows(conn, tables["bookmarks"], ["id", "name", "url", "icon", "categoryid", "orderid"]),
                           key=lambda row: (_order(row, "orderid"), _order(row, "id")))
        for index, row in enumerate(bookmarks):
            group = categories.get(row.get("categoryid")) or builder.group("书签", 500)
            builder.card(title=row.get("name"), group=group, urls=(row.get("url"),), icon=row.get("icon"), order=index)
    _warn(warnings, "flame.uploaded_icons", "Flame 里上传的自定义图标文件不在数据库中，这些卡片会改用内置图标或留空。")
    return _result("flame.db", builder, warnings)


def _heimdall_db(conn: sqlite3.Connection, tables: dict[str, str], warnings: list[dict]) -> dict:
    builder = _Builder("heimdall.items", warnings)
    rows = _rows(conn, tables["items"], ["id", "title", "url", "description", "colour", "icon", "type", "order", "deleted_at"])
    tags = {row.get("id"): row.get("title") for row in rows if row.get("type") == 1 and not row.get("deleted_at")}
    links: dict[Any, list] = {}
    for link in _rows(conn, tables["item_tag"], ["item_id", "tag_id"]):
        if link.get("tag_id") in tags:
            links.setdefault(link.get("item_id"), []).append(tags[link["tag_id"]])
    items = sorted((row for row in rows if row.get("type") in (0, None) and not row.get("deleted_at")),
                   key=lambda row: (_order(row, "order"), _order(row, "id")))
    for index, row in enumerate(items):
        item_tags = links.get(row.get("id")) or []
        group = builder.group(item_tags[0] if item_tags else "Heimdall", 0)
        builder.card(title=row.get("title"), group=group, urls=(row.get("url"),), icon=row.get("icon"),
                     description=row.get("description"), order=index,
                     metadata={"colour": _clean(row.get("colour"), 16)} if row.get("colour") else None)
    _warn(warnings, "heimdall.uploaded_icons", "Heimdall 上传的图标文件不在数据库中，这些卡片会改用内置图标或留空。")
    return _result("heimdall.db", builder, warnings)


def parse_sqlite(raw: bytes, warnings: list[dict]) -> dict:
    """Reads a Flame or Heimdall database read-only from a private temporary copy."""
    unsupported = {"format": "sqlite", "supported": False, "documents": [], "warnings": warnings}
    with tempfile.TemporaryDirectory(prefix="qm-import-") as folder:
        path = Path(folder) / "upload.sqlite"
        path.write_bytes(raw)
        try:
            conn = sqlite3.connect(f"{path.as_uri()}?mode=ro&immutable=1", uri=True)
        except sqlite3.Error:
            return {**unsupported, "unsupported_reason": "无法打开这个 SQLite 数据库。"}
        try:
            # Untrusted database: no schema-defined code, defensive mode, bounded values.
            conn.execute("PRAGMA trusted_schema=OFF")
            conn.execute("PRAGMA query_only=ON")
            if hasattr(sqlite3, "SQLITE_DBCONFIG_DEFENSIVE"):
                conn.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True)
            if hasattr(conn, "setlimit"):
                conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1_000_000)
            if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                return {**unsupported, "unsupported_reason": "数据库文件已损坏，请从源程序重新复制。"}
            tables = {name.lower(): name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
                      if isinstance(name, str) and _IDENTIFIER.fullmatch(name)}
            _warn(warnings, "sqlite.copy_while_stopped", "直接复制的数据库文件可能缺少源程序最近的改动；最好先停止源程序再复制。")
            if "items" in tables and "item_tag" in tables:
                return _heimdall_db(conn, tables, warnings)
            if ("apps" in tables or "bookmarks" in tables) and "categories" in tables:
                return _flame(conn, tables, warnings)
            return {**unsupported, "unsupported_reason": "这个 SQLite 数据库不是 Flame 或 Heimdall 的数据库。"}
        except sqlite3.Error:
            return {**unsupported, "unsupported_reason": "无法读取这个 SQLite 数据库。"}
        finally:
            conn.close()
