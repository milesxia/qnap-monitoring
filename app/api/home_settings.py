"""Home page settings shared by everyone (page title and slogan), and applying the
appearance saved from a Docker-Panel backup."""
from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.auth.dependencies import current_user, require_role

router = APIRouter(prefix="/api/home", tags=["home"])
SETTING_KEY = "home_settings"
DEFAULT_ENGINES = [
    {"id": "bing", "name": "Bing", "url": "https://www.bing.com/search?q={query}"},
    {"id": "baidu", "name": "百度", "url": "https://www.baidu.com/s?wd={query}"},
    {"id": "google", "name": "Google", "url": "https://www.google.com/search?q={query}"},
]
DEFAULT_HERO = {"slogan": True, "time": True, "date": True, "seconds": False, "search": True}
DEFAULTS: dict[str, Any] = {"page_title": "", "slogan": "", "imported": {}, "hero": DEFAULT_HERO,
                            "search_engines": DEFAULT_ENGINES, "default_engine": "bing", "group_bar": False}
MAX_ENGINES = 10
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_ENGINE_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")


class HeroBody(BaseModel):
    slogan: bool | None = None
    time: bool | None = None
    date: bool | None = None
    seconds: bool | None = None
    search: bool | None = None


class EngineBody(BaseModel):
    id: str | None = Field(default=None, max_length=32)
    name: str = Field(min_length=1, max_length=20)
    url: str = Field(min_length=10, max_length=300)


class HomeSettingsBody(BaseModel):
    page_title: str | None = Field(default=None, max_length=40)
    slogan: str | None = Field(default=None, max_length=120)
    hero: HeroBody | None = None
    search_engines: list[EngineBody] | None = Field(default=None, max_length=MAX_ENGINES)
    default_engine: str | None = Field(default=None, max_length=32)
    group_bar: bool | None = None


class ApplyImportBody(BaseModel):
    profile_id: str | None = Field(default=None, max_length=80)
    title_and_slogan: bool = True
    wallpaper: bool = True
    card_opacity: bool = True
    home_options: bool = True


def load(app_db: Any) -> dict[str, Any]:
    try:
        raw = json.loads(app_db.get_setting(SETTING_KEY, "") or "{}")
    except ValueError:
        raw = {}
    value = {**DEFAULTS, **{key: raw[key] for key in DEFAULTS if isinstance(raw, dict) and key in raw}}
    value["page_title"] = str(value["page_title"] or "")[:40]
    value["slogan"] = str(value["slogan"] or "")[:120]
    value["imported"] = value["imported"] if isinstance(value["imported"], dict) else {}
    hero = value["hero"] if isinstance(value["hero"], dict) else {}
    value["hero"] = {key: bool(hero.get(key, default)) for key, default in DEFAULT_HERO.items()}
    engines = clean_engines(value["search_engines"]) if isinstance(value["search_engines"], list) else []
    value["search_engines"] = engines or [dict(item) for item in DEFAULT_ENGINES]
    ids = [item["id"] for item in value["search_engines"]]
    value["default_engine"] = value["default_engine"] if value["default_engine"] in ids else ids[0]
    value["group_bar"] = bool(value["group_bar"])
    return value


def clean_engines(items: list[Any]) -> list[dict[str, str]]:
    """Search engines: a name and an http(s) address with {query} where the words go."""
    engines: list[dict[str, str]] = []
    for raw in items[:MAX_ENGINES]:
        if not isinstance(raw, dict):
            continue
        name = _clean(str(raw.get("name") or ""), 20)
        url = _clean(str(raw.get("url") or ""), 300)
        parsed = urlsplit(url.replace("{query}", "q"))
        if not name or "{query}" not in url or parsed.scheme not in {"http", "https"} or not parsed.hostname or " " in url:
            continue
        wanted = str(raw.get("id") or "").strip().lower()
        base = wanted if _ENGINE_ID.fullmatch(wanted) else re.sub(r"[^a-z0-9]+", "-", parsed.hostname.lower()).strip("-")[:24] or "engine"
        engine_id, suffix = base, 2
        while engine_id in {item["id"] for item in engines}:
            engine_id, suffix = f"{base[:28]}-{suffix}", suffix + 1
        engines.append({"id": engine_id, "name": name, "url": url})
    return engines


def public(value: dict[str, Any]) -> dict[str, Any]:
    return {key: value[key] for key in ("page_title", "slogan", "hero", "search_engines", "default_engine", "group_bar")}


def save(app_db: Any, value: dict[str, Any]) -> dict[str, Any]:
    app_db.set_setting(SETTING_KEY, json.dumps(value, ensure_ascii=False))
    return load(app_db)


def _clean(text: str | None, limit: int) -> str:
    return _CONTROL.sub("", text or "").strip()[:limit]


def _imports(request: Request):
    center = getattr(request.app.state, "security_center", None)
    return getattr(center, "imports", None) if center is not None else None


def _actor(user: dict) -> str:
    from app.services.security_center.middleware import actor_for_user
    try:
        return actor_for_user(user)
    except Exception:
        return str(user.get("username"))


def _latest_docker_panel(manager: Any, actor: str) -> dict[str, Any] | None:
    try:
        items = manager.list_profiles(actor)["items"]
    except Exception:
        return None
    return next((item for item in items if item["source_app"] == "Docker-Panel"), None)


@router.get("/settings")
def get_settings(request: Request, user=Depends(current_user)):
    value = load(request.app.state.app_db)
    result = public(value)
    if user.get("role") == "admin" and not user.get("display_link_id"):
        result["imported"] = value["imported"]
        manager = _imports(request)
        profile = _latest_docker_panel(manager, _actor(user)) if manager else None
        result["docker_panel_profile"] = {"profile_id": profile["profile_id"], "source_version": profile["source_version"],
                                          "created_at": profile["created_at"]} if profile else None
    return result


@router.put("/settings")
def put_settings(body: HomeSettingsBody, request: Request, user=Depends(require_role("admin"))):
    value = load(request.app.state.app_db)
    if body.page_title is not None:
        value["page_title"] = _clean(body.page_title, 40)
    if body.slogan is not None:
        value["slogan"] = _clean(body.slogan, 120)
    if body.hero is not None:
        value["hero"] = {**value["hero"], **body.hero.dict(exclude_none=True)}
    if body.search_engines is not None:
        engines = clean_engines([item.dict() for item in body.search_engines])
        if len(engines) != len(body.search_engines):
            raise HTTPException(status_code=422, detail={"code": "invalid_search_engine",
                                                         "message": "Each search engine needs a name and an http(s) address containing {query}"})
        value["search_engines"] = engines
    if body.default_engine is not None:
        value["default_engine"] = body.default_engine
    if body.group_bar is not None:
        value["group_bar"] = body.group_bar
    saved = save(request.app.state.app_db, value)
    request.app.state.app_db.audit(user, "home_settings_update", {"page_title": bool(saved["page_title"]), "slogan": bool(saved["slogan"]),
                                                                 "search_engines": len(saved["search_engines"]), "group_bar": saved["group_bar"]})
    return public(saved)


def _adopt_wallpaper(request: Request, user: dict, asset: dict[str, Any]) -> str | None:
    from app.api.appearance import wallpaper_store
    from app.storage.wallpaper_store import WallpaperError
    store = wallpaper_store(request)
    temp = store.temp_path()
    try:
        temp.write_bytes(asset["content"])
        item = store.adopt(user["id"], temp, "Docker-Panel " + str(asset["asset_path"]).rsplit("/", 1)[-1])
    except WallpaperError:
        temp.unlink(missing_ok=True)
        return None
    return item["wallpaper_id"] if item.get("kind") == "image" else None


@router.post("/settings/apply-docker-panel")
def apply_docker_panel(body: ApplyImportBody, request: Request, user=Depends(require_role("admin"))):
    """Apply the page title, slogan, wallpapers and card opacity saved from a
    Docker-Panel backup. Wallpapers become the administrator's own dashboard
    wallpaper; settings for later features (search engines, clock, card shape)
    are kept under ``imported`` for them."""
    from app.services.theme import normalize_theme
    manager = _imports(request)
    if manager is None:
        raise HTTPException(status_code=503, detail={"code": "imports_unavailable", "message": "Imports are not available"})
    actor = _actor(user)
    profile_ref = body.profile_id or (_latest_docker_panel(manager, actor) or {}).get("profile_id")
    if not profile_ref:
        raise HTTPException(status_code=404, detail={"code": "no_docker_panel_profile", "message": "Import a Docker-Panel backup first"})
    try:
        profile = manager.get_profile(profile_ref, actor)
    except Exception as exc:
        raise HTTPException(status_code=404, detail={"code": "source_profile_not_found", "message": "The imported Docker-Panel settings were not found"}) from exc
    if profile["source_app"] != "Docker-Panel":
        raise HTTPException(status_code=422, detail={"code": "not_docker_panel", "message": "This profile is not from Docker-Panel"})
    source = profile.get("settings") or {}
    value = load(request.app.state.app_db)
    applied: dict[str, Any] = {}
    if body.title_and_slogan:
        title = _clean(str(source.get("pageTitle") or ""), 40)
        slogan = _clean(str(source.get("slogan") or ""), 120)
        if title:
            value["page_title"] = title
            applied["page_title"] = title
        if slogan:
            value["slogan"] = slogan
            applied["slogan"] = slogan

    preferences = dict((request.app.state.app_db.get_user_preferences(user["id"]) or {}).get("preferences") or {})
    theme = normalize_theme(preferences.get("theme"))
    theme_changed = False
    if body.wallpaper:
        assets = {item["asset_path"]: item for item in profile.get("assets", [])}
        for key, slot in (("backgroundUrl", "desktop"), ("mobileBackgroundUrl", "mobile")):
            path = str(source.get(key) or "").removeprefix("/uploads/")
            if path not in assets:
                continue
            wallpaper_id = _adopt_wallpaper(request, user, manager.get_profile_asset(profile_ref, assets[path]["asset_id"], actor))
            if not wallpaper_id:
                continue
            applied[f"{slot}_wallpaper"] = wallpaper_id
            if slot == "desktop":
                theme["dashboard"]["wallpaper"].update({"kind": "image", "asset": wallpaper_id})
                theme_changed = True
            else:
                theme["dashboard"]["wallpaper"].update({"phone": "image", "phone_asset": wallpaper_id})
                theme_changed = True
    if body.card_opacity and isinstance(source.get("cardOpacity"), (int, float)):
        opacity = max(30, min(100, round(float(source["cardOpacity"]) * 100)))
        theme["dashboard"]["opacity"] = opacity
        applied["card_opacity"] = opacity
        theme_changed = True
    if body.card_opacity:
        if source.get("iconShape") in {"circle", "square", "rounded"}:
            theme["dashboard"]["icon_shape"] = source["iconShape"]
            applied["icon_shape"] = source["iconShape"]
            theme_changed = True
        if isinstance(source.get("cardRadius"), (int, float)) and not isinstance(source.get("cardRadius"), bool):
            theme["dashboard"]["card_radius"] = max(0, min(28, round(float(source["cardRadius"]))))
            applied["card_radius"] = theme["dashboard"]["card_radius"]
            theme_changed = True
    if theme_changed:
        preferences["theme"] = normalize_theme(theme)
        request.app.state.app_db.set_user_preferences(user["id"], preferences)

    if body.home_options:
        if any(key in source for key in ("showTime", "showSlogan", "showSearchBar")):
            prefs = _json_value(source.get("titlePrefsJson"), {})
            value["hero"].update({key: bool(source[name]) for key, name in (("time", "showTime"), ("date", "showTime"),
                                                                            ("slogan", "showSlogan"), ("search", "showSearchBar")) if name in source})
            if isinstance(prefs, dict) and "showSeconds" in prefs:
                value["hero"]["seconds"] = bool(prefs["showSeconds"])
            applied["hero"] = dict(value["hero"])
        engines = clean_engines(_json_value(source.get("searchEnginesJson"), []) or [])
        if engines:
            value["search_engines"] = engines
            applied["search_engines"] = len(engines)
            wanted = str(source.get("defaultSearchEngine") or "")
            if wanted in {item["id"] for item in engines}:
                value["default_engine"] = wanted
        if source.get("navMode") in {"bottom", "top", "side"}:
            value["group_bar"] = source["navMode"] == "bottom"
            applied["group_bar"] = value["group_bar"]

    # Kept for reference and later options (fonts, title styling).
    keep = ("cardRadius", "iconShape", "showTime", "showSlogan", "showSearchBar", "defaultSearchEngine",
            "searchEnginesJson", "titlePrefsJson", "navMode", "heroMode", "fontScale")
    value["imported"].update({key: source[key] for key in keep if key in source})
    value["imported"]["docker_panel_profile"] = profile_ref
    save(request.app.state.app_db, value)
    request.app.state.app_db.audit(user, "home_settings_apply_docker_panel", {key: True for key in applied})
    return {"applied": applied, **public(load(request.app.state.app_db))}


def _json_value(raw: Any, default: Any) -> Any:
    if isinstance(raw, (list, dict)):
        return raw
    try:
        return json.loads(raw) if isinstance(raw, str) and len(raw) <= 20000 else default
    except ValueError:
        return default
