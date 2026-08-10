from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from app.auth.dependencies import COOKIE_NAME, current_user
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
    }


def set_cookie(response: Response, token: str) -> None:
    ttl = settings.session_hours * 3600
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=ttl,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
        path="/",
    )


@router.post("/login")
def login(body: LoginBody, request: Request, response: Response):
    user = request.app.state.app_db.authenticate(body.username.strip(), body.password)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="用户名或密码错误")
    token = request.app.state.app_db.create_session(user["id"], settings.session_hours * 3600)
    set_cookie(response, token)
    request.app.state.app_db.audit(user, "login")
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
    verified = request.app.state.app_db.authenticate(user["username"], body.current_password)
    if not verified or verified["id"] != user["id"]:
        raise HTTPException(status_code=400, detail="当前密码不正确")
    request.app.state.app_db.set_password(user["id"], body.new_password, must_change=False)
    token = request.app.state.app_db.create_session(user["id"], settings.session_hours * 3600)
    set_cookie(response, token)
    updated = request.app.state.app_db.get_user(user["id"])
    request.app.state.app_db.audit(updated, "change_password")
    return {"user": public_user(updated)}
