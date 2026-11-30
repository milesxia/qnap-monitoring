from __future__ import annotations

from fastapi import Depends, HTTPException, Request, status

ROLE_LEVEL = {"viewer": 1, "operator": 2, "admin": 3}
COOKIE_NAME = "qnap_session"

# While an account still uses its initial or an admin-reset password it may
# only identify itself, change the password, adjust appearance or sign out.
PASSWORD_CHANGE_ALLOWED = {
    ("GET", "/api/auth/me"),
    ("POST", "/api/auth/change-password"),
    ("POST", "/api/auth/logout"),
    ("GET", "/api/auth/appearance"),
    ("PUT", "/api/auth/appearance"),
}
PASSWORD_CHANGE_REQUIRED = "请先修改初始密码。"


def current_user(request: Request):
    token = request.cookies.get(COOKIE_NAME)
    user = request.app.state.app_db.user_from_session(token)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="not authenticated")
    if user.get("must_change_password") and (request.method.upper(), request.url.path) not in PASSWORD_CHANGE_ALLOWED:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=PASSWORD_CHANGE_REQUIRED)
    return user


def require_role(minimum: str):
    def dependency(user=Depends(current_user)):
        if ROLE_LEVEL.get(user.get("role", ""), 0) < ROLE_LEVEL[minimum]:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="insufficient permission")
        return user

    return dependency
