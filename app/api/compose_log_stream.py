from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.auth.dependencies import require_role
from app.services.compose_log_stream import ComposeLogStreamOperations
from app.services.compose_operations import ComposeOperationError

router = APIRouter(tags=["compose-logs"])


def _compose_service(request: Request):
    service = getattr(request.app.state, "compose_service_operations", None)
    if service is None:
        raise HTTPException(
            status_code=503,
            detail={"code": "compose_service_operations_unavailable", "message": "Compose service operations are not initialized"},
        )
    return service


@router.get("/projects/{project_id}/services/{service_name}/logs/stream")
async def stream_compose_service_logs(
    project_id: str,
    service_name: str,
    request: Request,
    file: str | None = Query(default=None, max_length=64),
    tail: int = Query(default=200, ge=1, le=500),
    timestamps: bool = Query(default=True),
    since: str | None = Query(default=None, max_length=3),
    duration: int = Query(default=300, ge=1, le=300),
    user=Depends(require_role("operator")),
):
    operations = ComposeLogStreamOperations(_compose_service(request))
    try:
        spec = operations.prepare(
            project_id,
            service_name,
            file,
            tail=tail,
            timestamps=timestamps,
            since=since,
            duration_seconds=duration,
        )
    except ComposeOperationError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message, **exc.details},
        ) from exc

    return StreamingResponse(
        operations.stream(spec, is_disconnected=request.is_disconnected),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
