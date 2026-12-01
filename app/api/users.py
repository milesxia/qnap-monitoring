from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.auth.dependencies import COOKIE_NAME, require_role
from app.auth.login_guard import guard_for

router = APIRouter(prefix="/api/users", tags=["users"])


class CreateUserBody(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=10, max_length=256)
    role: str = Field(pattern="^(viewer|operator|admin)$")


class UpdateUserBody(BaseModel):
    role: str | None = Field(default=None, pattern="^(viewer|operator|admin)$")
    enabled: bool | None = None


class ResetPasswordBody(BaseModel):
    password: str = Field(min_length=10, max_length=256)


@router.get("")
def list_users(request: Request, user=Depends(require_role("admin"))):
    return {"users": request.app.state.app_db.list_users()}


@router.post("")
def create_user(body: CreateUserBody, request: Request, user=Depends(require_role("admin"))):
    try:
        created = request.app.state.app_db.create_user(body.username, body.password, body.role)
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="用户名已存在")
    request.app.state.app_db.audit(user, "create_user", {"target": created["username"], "role": created["role"]})
    return {"user": created}


@router.put("/{user_id}")
def update_user(user_id: int, body: UpdateUserBody, request: Request, user=Depends(require_role("admin"))):
    if user_id == user["id"] and body.enabled is False:
        raise HTTPException(status_code=400, detail="不能禁用当前登录账号")
    try:
        updated = request.app.state.app_db.update_user(user_id, body.role, body.enabled)
    except KeyError:
        raise HTTPException(status_code=404, detail="用户不存在")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    request.app.state.app_db.audit(user, "update_user", {"target_id": user_id, "role": body.role, "enabled": body.enabled})
    return {"user": updated}


@router.post("/{user_id}/reset-password")
def reset_password(user_id: int, body: ResetPasswordBody, request: Request, user=Depends(require_role("admin"))):
    try:
        target = request.app.state.app_db.get_user(user_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="用户不存在")
    request.app.state.app_db.set_password(user_id, body.password, must_change=True)
    guard_for(request.app).clear_account(target["username"])
    request.app.state.app_db.audit(user, "reset_password", {"target": target["username"]})
    return {"ok": True}


@router.delete("/{user_id}")
def delete_user(user_id: int, request: Request, user=Depends(require_role("admin"))):
    if user_id == user["id"]:
        raise HTTPException(status_code=400, detail="不能删除当前登录账号")
    try:
        request.app.state.app_db.delete_user(user_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    request.app.state.app_db.audit(user, "delete_user", {"target_id": user_id})
    return {"ok": True}


@router.get("/{user_id}/sessions")
def user_sessions(user_id: int, request: Request, user=Depends(require_role("admin"))):
    db = request.app.state.app_db
    try:
        db.get_user(user_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="用户不存在")
    current = request.cookies.get(COOKIE_NAME) if user_id == user["id"] else None
    return {"sessions": db.list_sessions(user_id, current)}


@router.post("/{user_id}/sessions/revoke-all")
def revoke_user_sessions(user_id: int, request: Request, user=Depends(require_role("admin"))):
    db = request.app.state.app_db
    try:
        target = db.get_user(user_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="用户不存在")
    keep = request.cookies.get(COOKIE_NAME) if user_id == user["id"] else None
    revoked = db.revoke_sessions(user_id, keep_token=keep)
    db.audit(user, "revoke_user_sessions", {"target": target["username"], "revoked": revoked})
    return {"revoked": revoked}
