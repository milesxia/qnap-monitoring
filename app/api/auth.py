from __future__ import annotations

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
