"""Display links: read-only, long-lived dashboards for wall screens on the local network."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from app.api.auth import public_user, set_cookie
from app.auth.dependencies import require_role
from app.auth.login_guard import client_address, describe_wait, guard_for, is_lan_request

router = APIRouter(tags=["display"])

DISPLAY_SESSION_SECONDS = 365 * 86400


class DisplayLinkBody(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    user_id: int


class ClaimBody(BaseModel):
    token: str = Field(min_length=20, max_length=200)


@router.get("/api/display-links")
def list_display_links(request: Request, user=Depends(require_role("admin"))):
    return {"items": request.app.state.app_db.list_display_links()}


@router.post("/api/display-links")
def create_display_link(body: DisplayLinkBody, request: Request, user=Depends(require_role("admin"))):
    db = request.app.state.app_db
    try:
        target = db.get_user(body.user_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="用户不存在")
    link, token = db.create_display_link(body.name, target["id"], user["username"])
    db.audit(user, "display_link_create", {"link_id": link["link_id"], "name": link["name"], "bound_user": target["username"]})
    return {"link": {**link, "username": target["username"]}, "token": token, "path": f"/display/{token}"}


@router.delete("/api/display-links/{link_id}")
def revoke_display_link(link_id: str, request: Request, user=Depends(require_role("admin"))):
    db = request.app.state.app_db
    if not db.revoke_display_link(link_id):
        raise HTTPException(status_code=404, detail="展示链接不存在")
    db.audit(user, "display_link_revoke", {"link_id": link_id})
    return {"ok": True}


@router.post("/api/display/claim")
def claim_display_link(body: ClaimBody, request: Request, response: Response):
    db = request.app.state.app_db
    address = client_address(request)
    if not is_lan_request(request):
        db.audit(None, "display_claim_rejected", {"address": address, "reason": "not_lan"})
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="展示链接只能在局域网内使用。")
    guard = guard_for(request.app)
    key = f"display:{address}"
    wait = guard.retry_after(key, address)
    if wait:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=f"尝试次数过多，请在 {describe_wait(wait)} 后再试。",
                            headers={"Retry-After": str(wait)})
    claimed = db.claim_display_link(body.token, DISPLAY_SESSION_SECONDS,
                                    user_agent=request.headers.get("user-agent", ""), client_address=address)
    if claimed is None:
        guard.record_failure(key, address)
        db.audit(None, "display_claim_failed", {"address": address})
        raise HTTPException(status_code=404, detail="展示链接无效或已被吊销。")
    token, link, user = claimed
    set_cookie(response, token, request, ttl=DISPLAY_SESSION_SECONDS)
    db.audit(user, "display_claim", {"link_id": link["link_id"], "address": address})
    return {"user": public_user({**user, "role": "viewer", "must_change_password": 0, "display_link_id": link["link_id"]})}
