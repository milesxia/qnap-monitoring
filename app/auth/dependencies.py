from __future__ import annotations

from fastapi import Depends, HTTPException, Request, status

ROLE_LEVEL = {"viewer": 1, "operator": 2, "admin": 3}
COOKIE_NAME = "qnap_session"


def current_user(request: Request):
    token = request.cookies.get(COOKIE_NAME)
    user = request.app.state.app_db.user_from_session(token)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="not authenticated")
    return user


def require_role(minimum: str):
    def dependency(user=Depends(current_user)):
        if ROLE_LEVEL.get(user.get("role", ""), 0) < ROLE_LEVEL[minimum]:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="insufficient permission")
        return user

    return dependency
