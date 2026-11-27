from __future__ import annotations

import hashlib
import ipaddress
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from starlette.responses import Response

from app.auth.dependencies import current_user, require_role
from app.config import settings
from app.services.navigation_icon_remote import (
    IconifyClient,
    IconRemoteError,
    SafeIconFetcher,
    discover_favicon,
    fetch_icon_url,
    sanitize_icon,
    validate_remote_url,
)
from app.storage.navigation_db import NavigationError, NavigationStore
from app.storage.navigation_icon_db import (
    DEFAULT_PROVIDER,
    NavigationIconStore,
    NavigationIconStoreError,
)

router = APIRouter(prefix="/icons", tags=["navigation-icons"])
ASSET_ROOT = Path(__file__).resolve().parents[1] / "assets" / "navigation-icons"
ICON_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
CACHE_ID_RE = re.compile(r"^[0-9a-f-]{36}$")
MAX_UPLOAD_BYTES = 512 * 1024


class ProviderBody(BaseModel):
    base_url: str = Field(min_length=8, max_length=512)


class IconifyImportBody(BaseModel):
    prefix: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=128)


class UrlImportBody(BaseModel):
    url: str = Field(min_length=8, max_length=2048)


class FaviconImportBody(BaseModel):
    website_url: str = Field(min_length=8, max_length=2048)


class AssignIconBody(BaseModel):
    icon_ref: str | None = Field(default=None, max_length=512)
    expected_updated_at: int | None = Field(default=None, ge=0)


def _icon_store(request: Request) -> NavigationIconStore:
    store = getattr(request.app.state, "navigation_icon_store", None)
    if store is None:
        config = getattr(request.app.state, "config", None)
        db_path = getattr(config, "app_db", settings.app_db)
        store = NavigationIconStore(Path(db_path))
        request.app.state.navigation_icon_store = store
    return store


def _navigation_store(request: Request) -> NavigationStore:
    store = getattr(request.app.state, "navigation_store", None)
    if store is None:
        config = getattr(request.app.state, "config", None)
        db_path = getattr(config, "app_db", settings.app_db)
        store = NavigationStore(Path(db_path))
        request.app.state.navigation_store = store
    return store


def _catalog() -> dict[str, Any]:
    path = ASSET_ROOT / "catalog.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=503, detail={"code": "icon_catalog_unavailable", "message": "Built-in icon catalog is unavailable"}) from exc
    if not isinstance(raw, dict) or raw.get("schema_version") != 1 or not isinstance(raw.get("icons"), list):
        raise HTTPException(status_code=503, detail={"code": "icon_catalog_invalid", "message": "Built-in icon catalog has an unsupported format"})
    return raw


def _catalog_index() -> dict[str, dict[str, Any]]:
    return {str(item.get("id")): item for item in _catalog()["icons"] if isinstance(item, dict) and ICON_ID_RE.fullmatch(str(item.get("id", "")))}


def _safe_builtin_path(item: dict[str, Any]) -> Path:
    relative = item.get("file")
    if not isinstance(relative, str) or not relative.startswith("icons/") or ".." in Path(relative).parts:
        raise HTTPException(status_code=503, detail={"code": "icon_asset_invalid", "message": "Built-in icon asset path is invalid"})
    root = ASSET_ROOT.resolve()
    candidate = ASSET_ROOT / relative
    if candidate.is_symlink():
        raise HTTPException(status_code=503, detail={"code": "icon_asset_invalid", "message": "Built-in icon asset is a symbolic link"})
    path = candidate.resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise HTTPException(status_code=503, detail={"code": "icon_asset_missing", "message": "Built-in icon asset is missing"})
    expected = item.get("sha256")
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    if not isinstance(expected, str) or actual != expected:
        raise HTTPException(status_code=503, detail={"code": "icon_asset_integrity", "message": "Built-in icon asset failed integrity verification"})
    return path


def _headers(mime: str, *, immutable: bool = False) -> dict[str, str]:
    cache_control = "public, max-age=31536000, immutable" if immutable else "private, max-age=300"
    return {
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; sandbox",
        "Cache-Control": cache_control,
        "Content-Disposition": "inline",
    }


def _map_error(exc: Exception) -> HTTPException:
    if isinstance(exc, IconRemoteError):
        return HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": str(exc)})
    if isinstance(exc, NavigationIconStoreError):
        return HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message})
    if isinstance(exc, NavigationError):
        return HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message, **exc.details})
    return HTTPException(status_code=500, detail={"code": "icon_operation_failed", "message": "Icon operation failed"})


def _audit(request: Request, user: dict, action: str, detail: dict[str, Any]) -> None:
    app_db = getattr(request.app.state, "app_db", None)
    if app_db is not None and hasattr(app_db, "audit"):
        try:
            app_db.audit(user, action, detail)
        except Exception:
            pass


def _provider(store: NavigationIconStore) -> str:
    return store.get_setting("iconify_base_url", DEFAULT_PROVIDER)


def _client(store: NavigationIconStore) -> IconifyClient:
    base_url = _provider(store)
    host = urlsplit(base_url).hostname or ""
    allowed_private_ips: set[str] = set()
    try:
        parsed_ip = ipaddress.ip_address(host)
        if parsed_ip.is_private and not parsed_ip.is_loopback and not parsed_ip.is_link_local and not parsed_ip.is_reserved and not parsed_ip.is_multicast and not parsed_ip.is_unspecified:
            allowed_private_ips.add(str(parsed_ip))
    except ValueError:
        # Hostnames are never allowed to resolve to private addresses. Use a numeric
        # RFC1918/ULA address for an explicitly configured LAN Iconify instance.
        pass
    return IconifyClient(base_url=base_url, fetcher=SafeIconFetcher(allowed_private_ips=allowed_private_ips))


def _cache_result(store: NavigationIconStore, result: dict[str, Any], source: str) -> dict[str, Any]:
    data, mime = sanitize_icon(result.get("data", b""), result.get("mime", ""))
    digest = hashlib.sha256(data).hexdigest()
    cached = store.put_icon(data, mime, result.get("metadata", {}), source, digest)
    cached["asset_url"] = f"/api/navigation/icons/assets/cache/{cached['cache_id']}"
    return cached


def _bounded_collection(value: dict[str, Any]) -> dict[str, Any]:
    # Keep collection browsing responses bounded even for very large Iconify sets.
    categories = value.get("categories") if isinstance(value.get("categories"), dict) else {}
    output: dict[str, list[str]] = {}
    remaining = 500
    for key, names in list(categories.items())[:100]:
        if remaining <= 0:
            break
        clean = [name for name in names if isinstance(name, str)][:remaining]
        if clean:
            output[str(key)[:128]] = clean
            remaining -= len(clean)
    uncategorized = [name for name in value.get("uncategorized", []) if isinstance(name, str)][:remaining]
    return {"prefix": value.get("prefix"), "title": value.get("title"), "info": value.get("info"),
            "total": value.get("total", 0), "uncategorized": uncategorized, "categories": output,
            "returned_names": 500 - remaining}


@router.get("/catalog")
def list_builtin_icons(
    query: str | None = Query(default=None, max_length=128),
    category: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=100, ge=1, le=100),
    user=Depends(current_user),
):
    icons = _catalog()["icons"]
    needle = (query or "").strip().casefold()
    category_key = (category or "").strip().casefold()
    output = []
    for item in icons:
        if not isinstance(item, dict):
            continue
        if category_key and str(item.get("category", "")).casefold() != category_key:
            continue
        searchable = " ".join([str(item.get("title", "")), str(item.get("id", "")), str(item.get("category", "")), *[str(x) for x in item.get("aliases", [])]]).casefold()
        if needle and needle not in searchable:
            continue
        output.append({"id": item["id"], "title": item.get("title", item["id"]), "category": item.get("category", "generic"),
                       "aliases": item.get("aliases", []), "brand_color": item.get("brand_color"),
                       "is_generic": bool(item.get("is_generic")), "icon_ref": "builtin:" + item["id"],
                       "asset_url": "/api/navigation/icons/assets/builtin/" + item["id"],
                       "source_url": item.get("source_url"), "collection": item.get("collection"),
                       "author": item.get("author"), "license": item.get("license"),
                       "license_scope": item.get("license_scope"), "brand_guidelines": item.get("brand_guidelines")})
        if len(output) >= limit:
            break
    return {"catalog_version": _catalog().get("catalog_version"), "total_returned": len(output), "icons": output}


@router.get("/categories")
def list_builtin_categories(user=Depends(current_user)):
    counts: dict[str, int] = {}
    for item in _catalog()["icons"]:
        category = str(item.get("category", "generic"))
        counts[category] = counts.get(category, 0) + 1
    return {"categories": [{"id": key, "count": counts[key]} for key in sorted(counts)]}


@router.get("/suggest")
def suggest_icon_for_image(image: str = Query(min_length=1, max_length=512), user=Depends(current_user)):
    reference = image.strip().lower().split("@", 1)[0]
    tail = reference.rsplit("/", 1)[-1]
    if ":" in tail:
        reference = reference.rsplit(":", 1)[0]
    matches = []
    for item in _catalog()["icons"]:
        repositories = item.get("image_repositories") if isinstance(item.get("image_repositories"), list) else []
        for repository in repositories:
            repo = str(repository).lower()
            if reference == repo or reference.endswith("/" + repo):
                matches.append(item)
                break
    matches.sort(key=lambda item: max((len(str(x)) for x in item.get("image_repositories", [])), default=0), reverse=True)
    return {"matches": [{"icon_ref": "builtin:" + item["id"], "id": item["id"], "title": item["title"],
                         "asset_url": "/api/navigation/icons/assets/builtin/" + item["id"],
                         "category": item.get("category"), "license": item.get("license")} for item in matches[:5]]}


@router.get("/assets/builtin/{icon_id}")
def get_builtin_icon(icon_id: str, user=Depends(current_user)):
    if not ICON_ID_RE.fullmatch(icon_id):
        raise HTTPException(status_code=404, detail={"code": "icon_not_found", "message": "Built-in icon was not found"})
    item = _catalog_index().get(icon_id)
    if item is None:
        raise HTTPException(status_code=404, detail={"code": "icon_not_found", "message": "Built-in icon was not found"})
    path = _safe_builtin_path(item)
    mime = item.get("mime_type", "image/svg+xml")
    return Response(content=path.read_bytes(), media_type=mime, headers=_headers(mime, immutable=True))


@router.get("/assets/cache/{cache_id}")
def get_cached_icon(cache_id: str, request: Request, user=Depends(current_user)):
    if not CACHE_ID_RE.fullmatch(cache_id):
        raise HTTPException(status_code=404, detail={"code": "icon_not_found", "message": "Cached icon was not found"})
    item = _icon_store(request).get_icon(cache_id)
    if item is None:
        # Stable fallback keeps cards usable if an imported asset was removed or cache was restored incompletely.
        fallback = _catalog_index().get("service")
        if fallback:
            path = _safe_builtin_path(fallback)
            return Response(content=path.read_bytes(), media_type=fallback.get("mime_type", "image/svg+xml"),
                            headers={**_headers(fallback.get("mime_type", "image/svg+xml")), "X-Icon-Fallback": "builtin:service"})
        raise HTTPException(status_code=404, detail={"code": "icon_not_found", "message": "Cached icon was not found"})
    return Response(content=item["content"], media_type=item["mime_type"], headers=_headers(item["mime_type"]))


@router.get("/resolve")
def resolve_icon(request: Request, icon_ref: str = Query(min_length=1, max_length=512), user=Depends(current_user)):
    store = _icon_store(request)
    if icon_ref.startswith("builtin:"):
        icon_id = icon_ref.split(":", 1)[1]
        if icon_id in _catalog_index():
            return {"icon_ref": icon_ref, "available": True, "type": "builtin",
                    "asset_url": f"/api/navigation/icons/assets/builtin/{icon_id}", "fallback_icon_ref": "builtin:service"}
    elif icon_ref.startswith("cache:"):
        item = store.get_by_ref(icon_ref)
        if item:
            return {"icon_ref": icon_ref, "available": True, "type": "cache",
                    "asset_url": f"/api/navigation/icons/assets/cache/{item['cache_id']}",
                    "metadata": item["metadata"], "fallback_icon_ref": "builtin:service"}
        return {"icon_ref": icon_ref, "available": False, "type": "missing", "asset_url": "/api/navigation/icons/assets/builtin/service",
                "fallback_icon_ref": "builtin:service"}
    elif icon_ref.startswith(("http://", "https://")):
        # Legacy direct URL refs are preserved for existing cards; new imports should use the local cache API.
        return {"icon_ref": icon_ref, "available": True, "type": "legacy_external", "asset_url": icon_ref,
                "cache_recommended": True, "fallback_icon_ref": "builtin:service"}
    return {"icon_ref": icon_ref, "available": False, "type": "unknown", "asset_url": "/api/navigation/icons/assets/builtin/service",
            "fallback_icon_ref": "builtin:service"}


@router.get("/provider")
def get_iconify_provider(request: Request, user=Depends(current_user)):
    return {"base_url": _provider(_icon_store(request)), "configured": True, "credential_required": False}


@router.put("/provider")
def set_iconify_provider(body: ProviderBody, request: Request, user=Depends(require_role("admin"))):
    try:
        normalized = validate_remote_url(body.base_url).rstrip("/")
        parts = urlsplit(normalized)
        if parts.query or parts.fragment:
            raise IconRemoteError("invalid_icon_provider", "Iconify provider URL must not contain a query or fragment")
        if parts.scheme != "https":
            # Plain HTTP is permitted only for an explicitly configured private numeric
            # LAN endpoint; public custom providers must use HTTPS.
            try:
                private_ip = ipaddress.ip_address(parts.hostname or "")
            except ValueError:
                private_ip = None
            if private_ip is None or not private_ip.is_private or private_ip.is_loopback or private_ip.is_link_local or private_ip.is_reserved or private_ip.is_multicast or private_ip.is_unspecified:
                raise IconRemoteError("icon_provider_https_required", "Public Iconify providers must use HTTPS")
        store = _icon_store(request)
        store.set_setting("iconify_base_url", normalized)
        _audit(request, user, "navigation.icons.provider.update", {"base_url": normalized})
        return {"base_url": normalized, "updated": True}
    except Exception as exc:
        raise _map_error(exc) from exc


@router.get("/iconify/collections")
def iconify_collections(request: Request, user=Depends(current_user)):
    try:
        collections = _client(_icon_store(request)).collections()
        items = [{"prefix": prefix, **info} for prefix, info in sorted(collections.items())[:500]]
        return {"provider": _provider(_icon_store(request)), "total_returned": len(items), "collections": items}
    except Exception as exc:
        raise _map_error(exc) from exc


@router.get("/iconify/search")
def iconify_search(
    request: Request,
    query: str = Query(min_length=1, max_length=128),
    prefix: str | None = Query(default=None, max_length=128),
    limit: int = Query(default=40, ge=1, le=100),
    user=Depends(current_user),
):
    try:
        result = _client(_icon_store(request)).search(query, prefix=prefix, limit=limit)
        result["provider"] = _provider(_icon_store(request))
        return result
    except Exception as exc:
        raise _map_error(exc) from exc


@router.get("/iconify/collection/{prefix}")
def iconify_collection(prefix: str, request: Request, user=Depends(current_user)):
    try:
        result = _bounded_collection(_client(_icon_store(request)).collection(prefix))
        result["provider"] = _provider(_icon_store(request))
        return result
    except Exception as exc:
        raise _map_error(exc) from exc


@router.post("/import/iconify", status_code=201)
def import_iconify_icon(body: IconifyImportBody, request: Request, user=Depends(require_role("admin"))):
    try:
        result = _client(_icon_store(request)).icon(body.prefix, body.name)
        cached = _cache_result(_icon_store(request), result, "iconify")
        _audit(request, user, "navigation.icons.import.iconify", {"icon_ref": cached["icon_ref"], "prefix": body.prefix, "name": body.name})
        return cached
    except Exception as exc:
        raise _map_error(exc) from exc


@router.post("/import/url", status_code=201)
def import_icon_url(body: UrlImportBody, request: Request, user=Depends(require_role("admin"))):
    try:
        result = fetch_icon_url(body.url)
        cached = _cache_result(_icon_store(request), result, "url")
        _audit(request, user, "navigation.icons.import.url", {"icon_ref": cached["icon_ref"], "source_url": result.get("metadata", {}).get("source_url")})
        return cached
    except Exception as exc:
        raise _map_error(exc) from exc


@router.post("/import/favicon", status_code=201)
def import_website_favicon(body: FaviconImportBody, request: Request, user=Depends(require_role("admin"))):
    try:
        result = discover_favicon(body.website_url)
        cached = _cache_result(_icon_store(request), result, "favicon")
        _audit(request, user, "navigation.icons.import.favicon", {"icon_ref": cached["icon_ref"], "website_url": result.get("metadata", {}).get("website_url")})
        return cached
    except Exception as exc:
        raise _map_error(exc) from exc


@router.post("/upload", status_code=201)
async def upload_icon(request: Request, filename: str = Query(default="uploaded-icon", min_length=1, max_length=128), user=Depends(require_role("admin"))):
    try:
        declared = request.headers.get("content-length")
        if declared:
            try:
                declared_size = int(declared)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail={"code": "invalid_content_length", "message": "Invalid Content-Length header"}) from exc
            if declared_size < 0 or declared_size > MAX_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail={"code": "icon_too_large", "message": "Uploaded icon exceeds 512 KiB"})
        data = await request.body()
        if not isinstance(data, bytes) or not data or len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail={"code": "icon_too_large", "message": "Uploaded icon must be between 1 byte and 512 KiB"})
        mime = request.headers.get("content-type", "")
        sanitized, safe_mime = sanitize_icon(data, mime)
        clean_name = re.sub(r"[^A-Za-z0-9._-]+", "-", filename).strip(".-_")[:96] or "uploaded-icon"
        metadata = {"source": "upload", "filename": clean_name,
                    "license": {"title": "Not provided by uploader", "spdx": "", "url": ""}}
        result = {"data": sanitized, "mime": safe_mime, "metadata": metadata}
        cached = _cache_result(_icon_store(request), result, "upload")
        _audit(request, user, "navigation.icons.upload", {"icon_ref": cached["icon_ref"], "filename": clean_name})
        return cached
    except HTTPException:
        raise
    except Exception as exc:
        raise _map_error(exc) from exc


@router.get("/cache")
def icon_cache_status(request: Request, user=Depends(require_role("operator"))):
    return _icon_store(request).stats()


@router.delete("/cache/{cache_id}")
def delete_cached_icon(cache_id: str, request: Request, user=Depends(require_role("admin"))):
    try:
        result = _icon_store(request).delete_icon(cache_id)
        _audit(request, user, "navigation.icons.cache.delete", result)
        return result
    except Exception as exc:
        raise _map_error(exc) from exc


@router.put("/cards/{card_id}")
def assign_card_icon(card_id: str, body: AssignIconBody, request: Request, user=Depends(require_role("admin"))):
    icon_ref = body.icon_ref
    if icon_ref is not None:
        if icon_ref.startswith("builtin:"):
            icon_id = icon_ref.split(":", 1)[1]
            if icon_id not in _catalog_index():
                raise HTTPException(status_code=422, detail={"code": "unknown_builtin_icon", "message": "Built-in icon does not exist"})
        elif icon_ref.startswith("cache:"):
            if _icon_store(request).get_by_ref(icon_ref) is None:
                raise HTTPException(status_code=422, detail={"code": "unknown_cached_icon", "message": "Cached icon does not exist"})
        else:
            raise HTTPException(status_code=422, detail={"code": "invalid_icon_ref", "message": "Select a built-in icon or import an icon into the local cache first"})
    try:
        card = _navigation_store(request).update_card(card_id, {"icon_ref": icon_ref}, body.expected_updated_at)
        _audit(request, user, "navigation.card.icon.update", {"card_id": card_id, "icon_ref": icon_ref})
        return {"card": card, "icon": resolve_icon(icon_ref=icon_ref or "builtin:service", request=request, user=user)}
    except Exception as exc:
        raise _map_error(exc) from exc


@router.get("/notice")
def get_icon_licenses(user=Depends(current_user)):
    path = ASSET_ROOT / "NOTICE.txt"
    if not path.is_file():
        raise HTTPException(status_code=503, detail={"code": "icon_notice_unavailable", "message": "Icon license notice is unavailable"})
    return {"notice": path.read_text(encoding="utf-8"), "license_files": ["licenses/simple-icons-CC0-1.0.txt", "licenses/dashboard-icons-Apache-2.0.txt", "licenses/simple-icons-DISCLAIMER.md"]}
