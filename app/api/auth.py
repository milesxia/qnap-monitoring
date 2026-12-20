from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from app.services.theme import normalize_theme
from pydantic import BaseModel, Field

from app.auth.dependencies import COOKIE_NAME, current_user
from app.auth.login_guard import client_address, describe_wait, guard_for, request_is_https
from app.config import settings

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class ChangePasswordBody(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=10, max_length=256)


class AppearancePreferencesBody(BaseModel):
    preferences: dict[str, Any] = Field(default_factory=dict)


_ALLOWED_SKINS = {"classic", "tech", "light", "glass", "wallboard"}
_ALLOWED_DENSITIES = {"compact", "standard", "spacious"}
_ALLOWED_LAYOUTS = {"auto", "wide", "focus"}
_ALLOWED_OVERVIEW_MODES = {"number", "ring", "gauge", "bar", "led", "lcd"}
_ALLOWED_CHART_MODES = {"line", "area", "smooth", "bar", "step"}
# Share of the home page given to live monitoring; the service cards take the rest.
_ALLOWED_HOME_SPLITS = {"40", "50", "60"}


def _clean_mode_map(raw: Any, allowed: set[str], max_items: int = 32) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    cleaned: dict[str, str] = {}
    for key, value in list(raw.items())[:max_items]:
        if isinstance(key, str) and isinstance(value, str) and value in allowed:
            cleaned[key[:64]] = value
    return cleaned


def normalize_appearance_preferences(raw: dict[str, Any]) -> dict[str, Any]:
    skin = raw.get("skin") if raw.get("skin") in _ALLOWED_SKINS else "classic"
    density = raw.get("density") if raw.get("density") in _ALLOWED_DENSITIES else "standard"
    layout = raw.get("layout") if raw.get("layout") in _ALLOWED_LAYOUTS else "auto"
    dashboard_template = raw.get("dashboardTemplate")
    if not isinstance(dashboard_template, str) or not dashboard_template.strip():
        dashboard_template = "p03-classic-panel"
    custom_templates = raw.get("customTemplates")
    if not isinstance(custom_templates, list):
        custom_templates = []
    custom_templates = [item for item in custom_templates[:24] if isinstance(item, dict)]
    return {
        "skin": skin,
        "density": density,
        "layout": layout,
        "homeSplit": raw.get("homeSplit") if raw.get("homeSplit") in _ALLOWED_HOME_SPLITS else "50",
        # Home layout: monitoring and cards side by side ("row") or stacked ("column"),
        # and whether the two sides trade places.
        "homeDirection": raw.get("homeDirection") if raw.get("homeDirection") in {"row", "column"} else "row",
        "homeSwap": raw.get("homeSwap") is True,
        # How cards open: new tab, same tab, a small window, or the built-in viewer.
        "openMode": raw.get("openMode") if raw.get("openMode") in {"tab", "same", "window", "viewer"} else "tab",
        # The dark skin the light/dark switch returns to.
        "darkSkin": raw.get("darkSkin") if raw.get("darkSkin") in _ALLOWED_SKINS - {"light"} else "classic",
        "dashboardTemplate": dashboard_template[:96],
        "widgetOverrides": _clean_mode_map(raw.get("widgetOverrides"), _ALLOWED_OVERVIEW_MODES),
        "chartOverrides": _clean_mode_map(raw.get("chartOverrides"), _ALLOWED_CHART_MODES),
        "customTemplates": custom_templates,
    }


def public_user(user: dict) -> dict:
    return {
        "id": user["id"],
        "username": user["username"],
        "role": user["role"],
        "enabled": bool(user["enabled"]),
        "must_change_password": bool(user["must_change_password"]),
        "last_login_at": user.get("last_login_at"),
        "display": bool(user.get("display_link_id")),
    }


def set_cookie(response: Response, token: str, request: Request | None = None, ttl: int | None = None) -> None:
    ttl = ttl or settings.session_hours * 3600
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=ttl,
        httponly=True,
        secure=settings.cookie_secure or (request is not None and request_is_https(request)),
        samesite="strict",
        path="/",
    )


@router.post("/login")
def login(body: LoginBody, request: Request, response: Response):
    db = request.app.state.app_db
    guard = guard_for(request.app)
    username = body.username.strip()
    address = client_address(request)
    wait = guard.retry_after(username, address)
    if wait:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=f"登录失败次数过多，请在 {describe_wait(wait)} 后再试。", headers={"Retry-After": str(wait)})
    user = db.authenticate(username, body.password)
    if not user:
        locked = guard.record_failure(username, address)
        db.audit(None, "login_failed", {"username": username[:64], "address": address, "locked_seconds": locked})
        if locked:
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=f"登录失败次数过多，请在 {describe_wait(locked)} 后再试。", headers={"Retry-After": str(locked)})
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="用户名或密码错误")
    guard.record_success(username)
    token = db.create_session(user["id"], settings.session_hours * 3600, user_agent=request.headers.get("user-agent", ""), client_address=address)
    set_cookie(response, token, request)
    db.audit(user, "login", {"address": address})
    return {"user": public_user(user)}


@router.post("/logout")
def logout(request: Request, response: Response, user=Depends(current_user)):
    request.app.state.app_db.delete_session(request.cookies.get(COOKIE_NAME))
    request.app.state.app_db.audit(user, "logout")
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"ok": True}


@router.get("/me")
def me(user=Depends(current_user)):
    return {"user": public_user(user)}




@router.get("/appearance")
def appearance_preferences(request: Request, user=Depends(current_user)):
    return request.app.state.app_db.get_user_preferences(user["id"])


@router.put("/appearance")
def update_appearance_preferences(body: AppearancePreferencesBody, request: Request, user=Depends(current_user)):
    cleaned = normalize_appearance_preferences(body.preferences)
    # The theme (accent, wallpaper) is saved through its own endpoint and kept here.
    stored = request.app.state.app_db.get_user_preferences(user["id"]).get("preferences") or {}
    if isinstance(stored.get("theme"), dict):
        cleaned["theme"] = normalize_theme(stored["theme"])
    try:
        result = request.app.state.app_db.set_user_preferences(user["id"], cleaned)
    except ValueError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    request.app.state.app_db.audit(
        user,
        "update_appearance",
        {"skin": cleaned["skin"], "density": cleaned["density"], "layout": cleaned["layout"], "dashboardTemplate": cleaned["dashboardTemplate"]},
    )
    return result


@router.post("/change-password")
def change_password(body: ChangePasswordBody, request: Request, response: Response, user=Depends(current_user)):
    db = request.app.state.app_db
    guard = guard_for(request.app)
    address = client_address(request)
    wait = guard.retry_after(user["username"], address)
    if wait:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=f"密码错误次数过多，请在 {describe_wait(wait)} 后再试。", headers={"Retry-After": str(wait)})
    verified = db.authenticate(user["username"], body.current_password)
    if not verified or verified["id"] != user["id"]:
        locked = guard.record_failure(user["username"], address)
        db.audit(user, "change_password_failed", {"address": address, "locked_seconds": locked})
        raise HTTPException(status_code=400, detail="当前密码不正确")
    if body.new_password == body.current_password:
        raise HTTPException(status_code=400, detail="新密码不能与当前密码相同")
    guard.record_success(user["username"])
    db.set_password(user["id"], body.new_password, must_change=False)
    if user["username"] == db.initial_user:
        db.clear_initial_password_note()
    token = db.create_session(user["id"], settings.session_hours * 3600, user_agent=request.headers.get("user-agent", ""), client_address=address)
    set_cookie(response, token, request)
    updated = db.get_user(user["id"])
    db.audit(updated, "change_password", {"address": address})
    return {"user": public_user(updated)}


@router.get("/sessions")
def my_sessions(request: Request, user=Depends(current_user)):
    return {"sessions": request.app.state.app_db.list_sessions(user["id"], request.cookies.get(COOKIE_NAME))}


@router.delete("/sessions/{session_id}")
def revoke_my_session(session_id: str, request: Request, response: Response, user=Depends(current_user)):
    db = request.app.state.app_db
    sessions = db.list_sessions(user["id"], request.cookies.get(COOKIE_NAME))
    target = next((item for item in sessions if item["session_id"] == session_id), None)
    if target is None:
        raise HTTPException(status_code=404, detail="会话不存在或已过期")
    db.revoke_session(user["id"], session_id)
    if target["current"]:
        response.delete_cookie(COOKIE_NAME, path="/")
    db.audit(user, "revoke_session", {"session_id": session_id, "current": target["current"]})
    return {"ok": True, "signed_out": target["current"]}


@router.post("/sessions/revoke-others")
def revoke_other_sessions(request: Request, user=Depends(current_user)):
    db = request.app.state.app_db
    revoked = db.revoke_sessions(user["id"], keep_token=request.cookies.get(COOKIE_NAME))
    db.audit(user, "revoke_other_sessions", {"revoked": revoked})
    return {"revoked": revoked}


# Opening the web terminal requires the password again within this window.
STEP_UP_SECONDS = 600


class StepUpBody(BaseModel):
    password: str = Field(min_length=1, max_length=256)


@router.get("/step-up")
def step_up_status(request: Request, user=Depends(current_user)):
    until = request.app.state.app_db.session_elevated_until(request.cookies.get(COOKIE_NAME))
    return {"elevated": bool(until), "expires_at": until or None}


@router.post("/step-up")
def step_up(body: StepUpBody, request: Request, user=Depends(current_user)):
    db = request.app.state.app_db
    guard = guard_for(request.app)
    address = client_address(request)
    wait = guard.retry_after(user["username"], address)
    if wait:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=f"密码错误次数过多，请在 {describe_wait(wait)} 后再试。", headers={"Retry-After": str(wait)})
    if not db.verify_password(user["id"], body.password):
        locked = guard.record_failure(user["username"], address)
        db.audit(user, "step_up_failed", {"address": address, "locked_seconds": locked})
        raise HTTPException(status_code=400, detail="密码不正确")
    guard.record_success(user["username"])
    until = db.elevate_session(request.cookies.get(COOKIE_NAME), STEP_UP_SECONDS)
    db.audit(user, "step_up", {"address": address, "expires_at": until})
    return {"elevated": bool(until), "expires_at": until or None}
