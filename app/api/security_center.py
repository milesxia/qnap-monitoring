from __future__ import annotations

import asyncio
import time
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
from app.auth.dependencies import COOKIE_NAME
from app.services.security_center.backup import BackupError, backup_online, inventory_native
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
    import_credentials: bool = False


class BackupInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    password: str = Field(min_length=12, max_length=1024)
    include_metrics: bool = False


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
    manager = center_for(request, imports=True).imports
    actor = actor_for(user)
    receipt = manager.commit(str(preview_id), actor, body.preview_digest, body.confirmation)
    if receipt.get("replayed"):
        return receipt
    if not body.import_credentials:
        manager.discard_credentials(str(preview_id), actor)
        return receipt
    # Accounts and keys from a Docker-Panel backup go straight into the encrypted
    # integration store and Lucky setting; only counts and names are returned.
    from app.services.security_center.credential_import import import_credentials
    from app.storage.address_policy_db import AddressPolicyStore
    state = request.app.state
    address_store = getattr(state, "address_policy_store", None)
    if address_store is None:
        address_store = AddressPolicyStore(manager.app_db)
        state.address_policy_store = address_store
    collected = manager.take_credentials(str(preview_id), actor)
    outcome = import_credentials(collected, getattr(state, "integration_manager", None), address_store)
    bound = manager.bind_integrations(outcome.pop("mapping"))
    credentials = {**outcome, "cards_bound": bound}
    try:
        request.app.state.app_db.audit(user, "navigation_import_credentials", {
            "integrations_created": len(outcome["integrations_created"]), "integrations_reused": len(outcome["integrations_reused"]),
            "integrations_failed": len(outcome["integrations_failed"]), "lucky": (outcome["lucky"] or {}).get("status"), "cards_bound": bound})
    except Exception:
        pass
    return {**receipt, "credentials": credentials}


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


@router.post("/backups/download")
async def download_backup(body: BackupInput, request: Request, user=Depends(require_role("admin"))):
    """Stream an encrypted backup of the panel's data while it runs."""
    center = center_for(request)
    db = request.app.state.app_db
    # The archive carries every account, credential and encryption key.
    if not db.session_elevated_until(request.cookies.get(COOKIE_NAME)):
        raise SecurityError("step_up_required", "Re-enter your password before downloading a backup", 403)
    lock = getattr(request.app.state, "backup_lock", None)
    if lock is None:
        lock = asyncio.Lock()
        request.app.state.backup_lock = lock
    if lock.locked():
        raise SecurityError("backup_busy", "Another backup is being created; try again when it finishes", 409)
    async with lock:
        encrypted, summary = await asyncio.to_thread(backup_online, center.data_dir, body.password,
                                                     include_metrics=body.include_metrics)
    db.audit(user, "backup_download", {"sha256": summary["sha256"], "bytes": len(encrypted),
                                        "files": summary["file_count"], "include_metrics": body.include_metrics})
    stamp = time.strftime("%Y%m%d-%H%M", time.localtime())
    return Response(content=encrypted, media_type="application/octet-stream", headers={
        "Content-Disposition": f'attachment; filename="qnap-monitoring-{stamp}.qnbk"',
        "X-Archive-SHA256": summary["sha256"],
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    })


class RestoreCheckInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    password: str = Field(min_length=1, max_length=1024)


class RestoreApplyInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    password: str = Field(min_length=1, max_length=1024)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    confirm: bool = False


def _restart_web_process(delay: float = 1.5) -> None:
    """Exit after the response is sent; supervisor starts the web process again."""
    import os
    import signal
    loop = asyncio.get_running_loop()
    loop.call_later(delay, os.kill, os.getpid(), signal.SIGTERM)


@router.get("/backups/restore")
def restore_status(request: Request, user=Depends(require_role("admin"))):
    from app.services.security_center import online_restore
    data_dir = center_for(request).data_dir
    return {"pending": online_restore.pending(data_dir), "last_result": online_restore.last_result(data_dir)}


@router.post("/backups/restore/upload", status_code=201)
async def upload_restore_archive(request: Request, user=Depends(require_role("admin"))):
    from app.services.security_center import online_restore
    from app.services.security_center.backup import MAX_ARCHIVE_BYTES
    center = center_for(request)
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_ARCHIVE_BYTES:
            raise SecurityError("upload_too_large", "The backup is larger than the restore limit", 413)
        raw.extend(chunk)
    try:
        return await asyncio.to_thread(online_restore.store, center.data_dir, bytes(raw))
    except BackupError as exc:
        raise SecurityError(exc.code, exc.message, 422) from exc


@router.post("/backups/restore/check")
async def check_restore_archive(body: RestoreCheckInput, request: Request, user=Depends(require_role("admin"))):
    from app.services.security_center import online_restore
    try:
        return await asyncio.to_thread(online_restore.check, center_for(request).data_dir, body.password)
    except BackupError as exc:
        raise SecurityError(exc.code, exc.message, 422) from exc


@router.delete("/backups/restore")
def discard_restore_archive(request: Request, user=Depends(require_role("admin"))):
    from app.services.security_center import online_restore
    online_restore.discard(center_for(request).data_dir)
    return {"discarded": True}


@router.post("/backups/restore/apply", status_code=202)
async def apply_restore(body: RestoreApplyInput, request: Request, user=Depends(require_role("admin"))):
    """Replace the panel's data with the staged backup: the web process restarts."""
    from app.services.security_center import online_restore
    db = request.app.state.app_db
    if not body.confirm:
        raise SecurityError("restore_confirmation_required", "Confirm the restore", 400)
    if not db.session_elevated_until(request.cookies.get(COOKIE_NAME)):
        raise SecurityError("step_up_required", "Re-enter your password before restoring a backup", 403)
    try:
        await asyncio.to_thread(online_restore.schedule, center_for(request).data_dir, body.password, body.sha256)
    except BackupError as exc:
        raise SecurityError(exc.code, exc.message, 422) from exc
    db.audit(user, "backup_restore_scheduled", {"sha256": body.sha256})
    _restart_web_process()
    return {"scheduled": True, "restarting": True}


@router.get("/account-events")
def account_events(request: Request, limit: int = Query(100, ge=1, le=500),
                   before: int | None = Query(None, ge=1, le=9223372036854775807),
                   failures: bool = Query(False), user=Depends(require_role("admin"))):
    """Sign-ins, password changes, session and display-link events from app.db."""
    items = request.app.state.app_db.list_audit(before=before, limit=limit, failures_only=failures)
    return {"events": items, "next_before": items[-1]["id"] if len(items) == limit else None}

