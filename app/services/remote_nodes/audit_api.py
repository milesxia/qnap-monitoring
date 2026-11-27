from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.auth.dependencies import require_role
from .audit_support import export_audit_rows, verify_audit_chain

router = APIRouter(tags=["security-audit-integrity"])


def _store(request):
    center = getattr(request.app.state, "security_center", None)
    if center is None or getattr(center, "store", None) is None:
        raise HTTPException(status_code=503, detail={"code": "audit_unavailable", "message": "Security audit storage is unavailable"})
    return center.store


@router.get("/api/security/audit/integrity")
def audit_integrity(request: Request, user=Depends(require_role("admin"))):
    return verify_audit_chain(_store(request))


@router.get("/api/security/audit/export")
def audit_export(request: Request, limit: int = 100000, user=Depends(require_role("admin"))):
    store = _store(request)
    rows = export_audit_rows(store, limit)
    def stream():
        import json
        for item in rows:
            yield json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n"
    return StreamingResponse(stream(), media_type="application/x-ndjson",
                             headers={"Content-Disposition": "attachment; filename=qnap-security-audit.jsonl"})
