from __future__ import annotations

import asyncio
import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from starlette.exceptions import HTTPException
from starlette.requests import ClientDisconnect

from app.auth.dependencies import require_role
from app.services.security_center.backup import BackupError, inventory_native
from app.services.security_center.common import SecurityError
from app.services.security_center.middleware import actor_for_user
from app.services.security_center.runtime import capabilities_for


LOG = logging.getLogger("qnap.security.api")
MAX_UPLOAD = 20 * 1024 * 1024
DecisionKey = Annotated[str, StringConstraints(min_length=1, max_length=256)]
DecisionValue = Annotated[str, StringConstraints(min_length=1, max_length=256)]


def error_response(code: str, message: str, status: int):
    return JSONResponse(status_code=status, content={"detail": {"code": code, "message": message}})


class SecurityRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def safe_handler(request: Request):
            try:
                return await handler(request)
            except SecurityError as exc:
                return error_response(exc.code, exc.message, exc.status_code)
            except BackupError as exc:
                return error_response(exc.code, exc.message, 409)
            except RequestValidationError:
                # Default Pydantic errors may echo uploaded text or submitted
                # values. These endpoints publish only a bounded stable error.
                return error_response("invalid_request", "The request contains invalid or unsupported fields", 422)
            except HTTPException as exc:
                if exc.status_code == 401:
                    return error_response("authentication_required", "An authenticated session is required", 401)
                if exc.status_code == 403:
                    return error_response("insufficient_permission", "This account cannot perform the requested operation", 403)
                if exc.status_code == 413:
                    return error_response("request_too_large", "The request exceeds this endpoint's size limit", 413)
                return error_response("request_rejected", "The request could not be accepted", exc.status_code)
            except ClientDisconnect:
                return error_response("upload_interrupted", "The upload ended before completion", 400)
            except Exception:
                request_id = getattr(request.state, "request_id", "unavailable")
                LOG.error("security_api_operation_failed request_id=%s", request_id)
                return error_response("security_operation_failed", "The security operation could not be completed", 500)

        return safe_handler


router = APIRouter(prefix="/api/security", tags=["security"], route_class=SecurityRoute)


class PreviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    decisions: dict[DecisionKey, DecisionValue] = Field(default_factory=dict, max_length=10000)


class CommitInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    preview_digest: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
    confirmation: str = Field(min_length=1, max_length=96)


def center_for(request: Request, *, imports: bool = False):
    center = getattr(request.app.state, "security_center", None)
    if center is None:
        raise SecurityError("security_unavailable", "The security storage is unavailable", 503)
    if imports and center.imports is None:
        raise SecurityError("import_bridge_unavailable", "The navigation import bridge is unavailable", 503)
    return center


def actor_for(user) -> str:
    try:
        return actor_for_user(user)
    except (ValueError, TypeError, AttributeError):
        raise SecurityError("account_identity_unavailable", "A persistent account identity is required", 503) from None


@router.get("/capabilities")
def capabilities(request: Request, user=Depends(require_role("viewer"))):
    return capabilities_for(request.app)


@router.get("/audit")
def audit(request: Request, limit: int = Query(100, ge=1, le=500),
          before: int | None = Query(None, ge=1, le=9223372036854775807),
          user=Depends(require_role("admin"))):
    return center_for(request).store.audit_rows(before=before, limit=limit)


@router.post("/imports/batches", status_code=201)
def new_batch(request: Request, user=Depends(require_role("admin"))):
    return center_for(request, imports=True).store.new_batch(actor_for(user))


@router.get("/imports/batches/{batch_id}")
def get_batch(batch_id: UUID, request: Request, user=Depends(require_role("admin"))):
    return center_for(request).store.files(str(batch_id), actor_for(user))


@router.post("/imports/batches/{batch_id}/files", status_code=201)
async def upload_file(batch_id: UUID, request: Request,
                      filename: str = Query(..., min_length=1, max_length=255, pattern=r"^[^/\\\x00-\x1f\x7f]+$"),
                      user=Depends(require_role("admin"))):
    center = center_for(request, imports=True)
    actor = actor_for(user)
    if filename in {".", ".."}:
        raise SecurityError("invalid_filename", "Use a plain file basename", 422)
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            declared_size = int(content_length)
        except ValueError:
            raise SecurityError("invalid_content_length", "The upload size header is invalid", 400) from None
        if declared_size < 0:
            raise SecurityError("invalid_content_length", "The upload size header is invalid", 400)
        if declared_size > MAX_UPLOAD:
            raise SecurityError("upload_too_large", "Each uploaded file is limited to 20 MiB", 413)
    encoding = request.headers.get("content-encoding", "identity").lower()
    if encoding != "identity":
        raise SecurityError("content_encoding_unsupported", "Upload the original file bytes without HTTP content encoding", 415)
    async with center.upload_slots:
        # Ownership is checked before receiving the body and checked again by
        # the import manager when it mutates this batch.
        await asyncio.to_thread(center.store.batch, str(batch_id), actor)
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > MAX_UPLOAD:
                raise SecurityError("upload_too_large", "Each uploaded file is limited to 20 MiB", 413)
            raw.extend(chunk)
        return await asyncio.to_thread(center.imports.stage, str(batch_id), actor, filename, bytes(raw))


@router.delete("/imports/batches/{batch_id}/files/{file_id}")
def delete_file(batch_id: UUID, file_id: UUID, request: Request,
                user=Depends(require_role("admin"))):
    return center_for(request).store.delete_file(str(batch_id), str(file_id), actor_for(user))


@router.post("/imports/batches/{batch_id}/preview")
def preview(batch_id: UUID, body: PreviewInput, request: Request,
            user=Depends(require_role("admin"))):
    return center_for(request, imports=True).imports.preview(str(batch_id), actor_for(user), body.decisions)


@router.post("/imports/previews/{preview_id}/commit")
def commit(preview_id: UUID, body: CommitInput, request: Request,
           user=Depends(require_role("admin"))):
    return center_for(request, imports=True).imports.commit(str(preview_id), actor_for(user),
                                                          body.preview_digest, body.confirmation)


@router.get("/imports/profiles")
def list_import_profiles(request: Request, user=Depends(require_role("admin"))):
    return center_for(request, imports=True).imports.list_profiles(actor_for(user))


@router.get("/imports/profiles/{profile_id}")
def get_import_profile(profile_id: str, request: Request, user=Depends(require_role("admin"))):
    return center_for(request, imports=True).imports.get_profile(profile_id, actor_for(user))


@router.get("/imports/profiles/{profile_id}/assets/{asset_id}")
def get_import_profile_asset(profile_id: str, asset_id: str, request: Request,
                             user=Depends(require_role("admin"))):
    item = center_for(request, imports=True).imports.get_profile_asset(profile_id, asset_id, actor_for(user))
    safe_name = item["asset_path"].replace("/", "_").replace('"', "_")[:160]
    return Response(content=item["content"], media_type=item["mime_type"], headers={
        "Content-Disposition": f'attachment; filename="{safe_name}"',
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
    })


@router.get("/navigation/export")
def export_navigation(request: Request, user=Depends(require_role("admin"))):
    return center_for(request, imports=True).imports.export_navigation(actor_for(user))


@router.get("/backups/inventory")
def backup_inventory(request: Request, user=Depends(require_role("admin"))):
    return inventory_native(center_for(request).data_dir)
