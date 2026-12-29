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


# The six design languages, and how each one is shown.
DESIGNS = ("glass", "blocks", "type", "dots", "grid", "keys")
DEFAULT_APPEARANCE: dict[str, Any] = {
    "design": "glass", "scheme": "auto", "motion": "full", "tileSize": "m",
    # Share of the home page given to the system data, side by side or stacked,
    # and whether the two sides trade places.
    # "phoneSplit" is the upper part's share on phones, which are always stacked.
    "homeSplit": 34, "phoneSplit": 40, "homeDirection": "row", "homeSwap": False, "phoneSwap": False,
    # Phones show both parts one above the other ("split") or one at a time ("single").
    "phoneView": "split",
    # How cards open: new tab, same tab, a small window, or the built-in viewer.
    "openMode": "tab",
    # The system side: which windows in which order, how wide, and which main figures are left out.
    # Phones follow the wide arrangement until they have their own.
    "systemLayout": {"wide": {"order": ["main", "temps", "fans", "cards", "storage", "network", "processes", "device"], "sizes": {}, "hidden": []}, "phone": None},
}
SYSTEM_WINDOWS = tuple(DEFAULT_APPEARANCE["systemLayout"]["wide"]["order"])
MAIN_FIGURES = ("time", "cpu", "memory", "heat", "storage", "network")
_CHOICES = {
    "design": set(DESIGNS), "scheme": {"auto", "light", "dark"}, "motion": {"off", "soft", "full"},
    "tileSize": {"s", "m", "l"}, "homeDirection": {"row", "column"}, "openMode": {"tab", "same", "window", "viewer"},
}
SPLIT_MIN, SPLIT_MAX = 22, 70


def _arrangement(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict) or not isinstance(raw.get("order"), list):
        return None
    sizes = raw.get("sizes") if isinstance(raw.get("sizes"), dict) else {}
    hidden = raw.get("hidden") if isinstance(raw.get("hidden"), list) else []
    return {"order": [item for item in dict.fromkeys(value for value in raw["order"][:20] if isinstance(value, str)) if item in SYSTEM_WINDOWS],
            "sizes": {key: sizes[key] for key in SYSTEM_WINDOWS if sizes.get(key) in ("narrow", "wide")},
            "hidden": [key for key in MAIN_FIGURES if key in hidden]}


def _system_layout(raw: Any, windows: Any) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    # 11.0.0-alpha.9 kept only the order of the windows; the main figures always came first.
    before = _arrangement({"order": ["main", *windows]}) if isinstance(windows, list) else None
    return {"wide": _arrangement(raw.get("wide")) or before or _arrangement({"order": list(SYSTEM_WINDOWS)}), "phone": _arrangement(raw.get("phone"))}


def normalize_appearance_preferences(raw: dict[str, Any]) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    cleaned = {**DEFAULT_APPEARANCE, "systemLayout": _system_layout(raw.get("systemLayout"), raw.get("homeWindows"))}
    for key, allowed in _CHOICES.items():
        if raw.get(key) in allowed:
            cleaned[key] = raw[key]
    cleaned["homeSwap"] = raw.get("homeSwap") is True
    cleaned["phoneSwap"] = raw.get("phoneSwap", raw.get("homeSwap")) is True
    cleaned["phoneView"] = "single" if raw.get("phoneView") == "single" else "split"
    # Preferences saved before 11.0.0-alpha.8 have no design; their 40/50/60 split was for the old page.
    if raw.get("design") in _CHOICES["design"]:
        for key in ("homeSplit", "phoneSplit"):
            share = raw.get(key)
            if isinstance(share, (int, float)) and not isinstance(share, bool) and share == share:
                cleaned[key] = round(max(SPLIT_MIN, min(SPLIT_MAX, share)))
    return cleaned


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
        {"design": cleaned["design"], "scheme": cleaned["scheme"], "motion": cleaned["motion"]},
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
