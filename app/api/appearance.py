"""Theme settings and wallpaper uploads for the signed-in user."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from app.auth.dependencies import current_user
from app.config import settings
from app.services.theme import drop_asset, normalize_theme, referenced_assets
from app.storage.wallpaper_store import VIDEO_MAX_BYTES, WallpaperError, WallpaperStore

router = APIRouter(tags=["appearance"])
_ID = re.compile(r"^wp_[A-Za-z0-9_-]{16,40}$")


class ThemeBody(BaseModel):
    theme: dict[str, Any] = Field(default_factory=dict)


def wallpaper_store(request: Request) -> WallpaperStore:
    store = getattr(request.app.state, "wallpaper_store", None)
    if store is None:
        db_path = Path(getattr(request.app.state.app_db, "path", None) or settings.app_db)
        store = WallpaperStore(db_path, db_path.parent / "wallpapers")
        store.prune()
        request.app.state.wallpaper_store = store
    return store


def _error(exc: WallpaperError) -> JSONResponse:
    return JSONResponse({"detail": str(exc), "code": exc.code}, status_code=exc.status_code)


def _preferences(request: Request, user: dict) -> dict[str, Any]:
    stored = request.app.state.app_db.get_user_preferences(user["id"])
    return dict(stored.get("preferences") or {})


@router.put("/api/auth/appearance/theme")
def update_theme(body: ThemeBody, request: Request, user=Depends(current_user)):
    theme = normalize_theme(body.theme)
    store = wallpaper_store(request)
    for scope, kind, asset in referenced_assets(theme):
        row = store.get(user["id"], asset)
        if not row or row["kind"] != kind:
            return JSONResponse({"detail": "所选壁纸不存在，可能已被删除。", "code": "wallpaper_not_found", "scope": scope}, status_code=422)
    preferences = _preferences(request, user)
    preferences["theme"] = theme
    try:
        result = request.app.state.app_db.set_user_preferences(user["id"], preferences)
    except ValueError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    request.app.state.app_db.audit(user, "update_theme", {scope: theme[scope]["wallpaper"]["kind"] for scope in theme})
    return {"theme": theme, "updated_at": result["updated_at"]}


@router.get("/api/appearance/wallpapers")
def list_wallpapers(request: Request, user=Depends(current_user)):
    store = wallpaper_store(request)
    return {"items": store.list(user["id"]), "usage": store.usage(user["id"]), "limits": store.limits()}


@router.post("/api/appearance/wallpapers", status_code=201)
async def upload_wallpaper(request: Request, user=Depends(current_user)):
    store = wallpaper_store(request)
    declared = request.headers.get("content-length")
    try:
        if declared and declared.isdigit() and int(declared) > VIDEO_MAX_BYTES:
            raise WallpaperError("wallpaper_too_large", f"文件不能超过 {VIDEO_MAX_BYTES // (1024 * 1024)} MB。", 413)
        store.check_room(user["id"])
    except WallpaperError as exc:
        return _error(exc)
    temp = store.temp_path()
    received = 0
    try:
        with temp.open("wb") as handle:
            async for chunk in request.stream():
                received += len(chunk)
                if received > VIDEO_MAX_BYTES:
                    raise WallpaperError("wallpaper_too_large", f"文件不能超过 {VIDEO_MAX_BYTES // (1024 * 1024)} MB。", 413)
                handle.write(chunk)
        item = store.adopt(user["id"], temp, unquote(request.headers.get("x-file-name", "")))
    except WallpaperError as exc:
        temp.unlink(missing_ok=True)
        return _error(exc)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    request.app.state.app_db.audit(user, "upload_wallpaper", {"wallpaper_id": item["wallpaper_id"], "kind": item["kind"], "size": item["size"]})
    return item


@router.get("/api/appearance/wallpapers/{wallpaper_id}")
def wallpaper_file(wallpaper_id: str, request: Request, user=Depends(current_user)):
    row = wallpaper_store(request).get(user["id"], wallpaper_id) if _ID.match(wallpaper_id) else None
    path = wallpaper_store(request).path_for(row) if row else None
    if not row or not path.is_file():
        raise HTTPException(status_code=404, detail="wallpaper not found")
    # Ids are never reused, so the browser may keep the file; wall screens
    # would otherwise download a video again on every load.
    return FileResponse(path, media_type=row["mime"], content_disposition_type="inline", headers={
        "Cache-Control": "private, max-age=31536000, immutable",
        "Content-Security-Policy": "default-src 'none'; sandbox",
    })


@router.delete("/api/appearance/wallpapers/{wallpaper_id}")
def delete_wallpaper(wallpaper_id: str, request: Request, user=Depends(current_user)):
    if not _ID.match(wallpaper_id) or not wallpaper_store(request).delete(user["id"], wallpaper_id):
        raise HTTPException(status_code=404, detail="wallpaper not found")
    preferences = _preferences(request, user)
    theme = normalize_theme(preferences.get("theme")) if isinstance(preferences.get("theme"), dict) else None
    if theme and drop_asset(theme, wallpaper_id):
        preferences["theme"] = theme
        request.app.state.app_db.set_user_preferences(user["id"], preferences)
    request.app.state.app_db.audit(user, "delete_wallpaper", {"wallpaper_id": wallpaper_id})
    return {"deleted": True, "theme": theme}
