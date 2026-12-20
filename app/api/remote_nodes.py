from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
import time
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile, File, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field
from starlette.responses import JSONResponse, Response

from app.auth.dependencies import require_role
from app.services.remote_nodes import RemoteNodeError, RemoteNodeManager

router = APIRouter(tags=["remote-nodes"])


def manager(request: Request) -> RemoteNodeManager:
    value = getattr(request.app.state, "remote_node_manager", None)
    if value is None:
        raise HTTPException(status_code=503, detail={"code": "remote_nodes_not_ready", "message": "Remote node service is not ready"})
    return value


def _raise(exc: RemoteNodeError):
    raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": str(exc)})


def _actor(user: dict) -> str:
    return str(user.get("username") or user.get("user") or user.get("id") or "unknown")[:120]


def _resolve_key(mgr: RemoteNodeManager, data: dict) -> dict:
    """Swap a panel-managed key id for its private key before the normal checks run."""
    key_id = data.pop("key_id", None)
    if key_id:
        data["private_key"] = mgr.ssh_keys.private_key(key_id)
        data["passphrase"] = ""
        data["auth_method"] = "key"
    return data


def _audit(mgr: RemoteNodeManager, user: dict, action: str, target: str, result: str, detail: dict | None = None):
    mgr.audit(actor=_actor(user), role=str(user.get("role") or "unknown"), action=action,
              target=target, result=result, detail=detail or {})


class SSHNodeInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    host: str = Field(min_length=1, max_length=253)
    port: int = Field(default=22, ge=1, le=65535)
    username: str = Field(min_length=1, max_length=128)
    docker_binary: str = Field(default="docker", min_length=1, max_length=512)
    auth_method: str = Field(default="key", pattern="^(key|password|key_or_password)$")
    private_key: str = Field(default="", max_length=65536)
    passphrase: str = Field(default="", max_length=2048)
    password: str = Field(default="", max_length=2048)
    mutations_enabled: bool = False
    file_roots: list[str] = Field(default_factory=lambda: ["/share/Container"], max_length=32)
    compose_roots: list[str] = Field(default_factory=lambda: ["/share/Container"], max_length=32)
    key_id: str = Field(default="", max_length=64)


class SSHNodeUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    username: str | None = Field(default=None, min_length=1, max_length=128)
    docker_binary: str | None = Field(default=None, min_length=1, max_length=512)
    auth_method: str | None = Field(default=None, pattern="^(key|password|key_or_password)$")
    private_key: str | None = Field(default=None, max_length=65536)
    passphrase: str | None = Field(default=None, max_length=2048)
    password: str | None = Field(default=None, max_length=2048)
    mutations_enabled: bool | None = None
    file_roots: list[str] | None = Field(default=None, max_length=32)
    compose_roots: list[str] | None = Field(default=None, max_length=32)
    key_id: str | None = Field(default=None, max_length=64)


class SSHKeyInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class TrustHostKeyInput(BaseModel):
    fingerprint: str = Field(min_length=20, max_length=128)


class ConfirmActionInput(BaseModel):
    confirm: bool = False


class ComposeActionInput(BaseModel):
    compose_file: str = Field(min_length=1, max_length=2048)
    action: str = Field(pattern="^(up|down|restart|pull)$")
    confirm: bool = False


class EnrollmentInput(BaseModel):
    node_name: str = Field(min_length=1, max_length=100)
    ttl_seconds: int = Field(default=900, ge=60, le=3600)


@router.get("/api/nodes")
def list_nodes(request: Request, user=Depends(require_role("viewer"))):
    return {"items": manager(request).list_nodes()}


@router.post("/api/nodes")
def create_ssh_node(body: SSHNodeInput, request: Request, user=Depends(require_role("admin"))):
    mgr = manager(request)
    try:
        item = mgr.create_ssh_node(_resolve_key(mgr, body.model_dump()), _actor(user))
        _audit(mgr, user, "remote_node.create", item["node_id"], "success", {"transport": "ssh"})
        return item
    except RemoteNodeError as exc:
        _audit(mgr, user, "remote_node.create", body.name, "failed", {"error_code": exc.code})
        _raise(exc)


@router.get("/api/nodes/{node_id}")
def get_node(node_id: str, request: Request, user=Depends(require_role("viewer"))):
    try:
        return manager(request).get_node(node_id)
    except RemoteNodeError as exc:
        _raise(exc)


@router.get("/api/nodes/{node_id}/metrics")
def node_metrics(node_id: str, request: Request, hours: int = 6, user=Depends(require_role("operator"))):
    """CPU, memory, disk and network history; SSH nodes are read now if the last sample is old."""
    try:
        return manager(request).node_metrics(node_id, hours)
    except RemoteNodeError as exc:
        _raise(exc)


class NodeSettingsInput(BaseModel):
    credential_days: int


@router.get("/api/node-settings")
def get_node_settings(request: Request, user=Depends(require_role("operator"))):
    return {"credential_days": manager(request).credential_days()}


@router.put("/api/node-settings")
def put_node_settings(body: NodeSettingsInput, request: Request, user=Depends(require_role("admin"))):
    mgr = manager(request)
    try:
        days = mgr.set_credential_days(body.credential_days)
    except RemoteNodeError as exc:
        _raise(exc)
    _audit(mgr, user, "remote_node.settings", "agent_credentials", "success", {"credential_days": days})
    return {"credential_days": days}


@router.patch("/api/nodes/{node_id}")
def update_node(node_id: str, body: SSHNodeUpdate, request: Request, user=Depends(require_role("admin"))):
    mgr = manager(request)
    try:
        item = mgr.update_node(node_id, _resolve_key(mgr, body.model_dump(exclude_unset=True)))
        _audit(mgr, user, "remote_node.update", node_id, "success", {"credentials_updated": any(k in body.model_fields_set for k in ("private_key", "password"))})
        return item
    except RemoteNodeError as exc:
        _audit(mgr, user, "remote_node.update", node_id, "failed", {"error_code": exc.code})
        _raise(exc)


@router.delete("/api/nodes/{node_id}")
def revoke_node(node_id: str, request: Request, user=Depends(require_role("admin"))):
    mgr = manager(request)
    try:
        result = mgr.revoke_node(node_id)
        _audit(mgr, user, "remote_node.revoke", node_id, "success")
        return result
    except RemoteNodeError as exc:
        _audit(mgr, user, "remote_node.revoke", node_id, "failed", {"error_code": exc.code})
        _raise(exc)


@router.post("/api/nodes/{node_id}/ssh/host-key/probe")
def probe_host_key(node_id: str, request: Request, user=Depends(require_role("admin"))):
    mgr = manager(request)
    try:
        result = mgr.probe_node_host_key(node_id)
        _audit(mgr, user, "ssh.host_key.probe", node_id, "success", {"fingerprint": result["fingerprint"]})
        return result
    except RemoteNodeError as exc:
        _audit(mgr, user, "ssh.host_key.probe", node_id, "failed", {"error_code": exc.code})
        _raise(exc)


@router.post("/api/nodes/{node_id}/ssh/host-key/trust")
def trust_host_key(node_id: str, body: TrustHostKeyInput, request: Request, user=Depends(require_role("admin"))):
    mgr = manager(request)
    try:
        result = mgr.trust_node_host_key(node_id, body.fingerprint)
        _audit(mgr, user, "ssh.host_key.trust", node_id, "success", {"fingerprint": body.fingerprint})
        return result
    except RemoteNodeError as exc:
        _audit(mgr, user, "ssh.host_key.trust", node_id, "failed", {"error_code": exc.code})
        _raise(exc)


@router.post("/api/nodes/{node_id}/ssh/test")
def test_ssh_node(node_id: str, request: Request, user=Depends(require_role("operator"))):
    mgr = manager(request)
    try:
        result = mgr.test_ssh_node(node_id)
        _audit(mgr, user, "ssh.connection.test", node_id, "success", {"docker_available": result["docker_available"]})
        return result
    except RemoteNodeError as exc:
        _audit(mgr, user, "ssh.connection.test", node_id, "failed", {"error_code": exc.code})
        _raise(exc)


@router.get("/api/nodes/{node_id}/docker/summary")
def docker_summary(node_id: str, request: Request, user=Depends(require_role("viewer"))):
    try:
        return manager(request).docker_summary(node_id)
    except RemoteNodeError as exc:
        _raise(exc)


@router.get("/api/nodes/{node_id}/docker/containers")
def docker_containers(node_id: str, request: Request, user=Depends(require_role("viewer"))):
    try:
        return manager(request).docker_containers(node_id)
    except RemoteNodeError as exc:
        _raise(exc)


@router.get("/api/nodes/{node_id}/docker/containers/{container_id}")
def docker_inspect(node_id: str, container_id: str, request: Request, user=Depends(require_role("viewer"))):
    try:
        return manager(request).docker_inspect(node_id, container_id)
    except RemoteNodeError as exc:
        _raise(exc)


@router.get("/api/nodes/{node_id}/docker/containers/{container_id}/logs")
def docker_logs(node_id: str, container_id: str, request: Request, tail: int = 200, user=Depends(require_role("operator"))):
    mgr = manager(request)
    try:
        result = mgr.docker_logs(node_id, container_id, tail)
        _audit(mgr, user, "remote_docker.logs", node_id + "/" + container_id, "success", {"tail": max(1, min(int(tail), 1000))})
        return result
    except RemoteNodeError as exc:
        _audit(mgr, user, "remote_docker.logs", node_id + "/" + container_id, "failed", {"error_code": exc.code})
        _raise(exc)


@router.post("/api/nodes/{node_id}/docker/containers/{container_id}/actions/{action}")
def docker_action(node_id: str, container_id: str, action: str, body: ConfirmActionInput,
                  request: Request, user=Depends(require_role("operator"))):
    mgr = manager(request)
    try:
        result = mgr.docker_action(node_id, container_id, action, body.confirm)
        _audit(mgr, user, "remote_docker." + action, node_id + "/" + container_id, "accepted" if result.get("status") == "queued" else "success",
               {"operation": action, "node_id": node_id})
        return result
    except RemoteNodeError as exc:
        _audit(mgr, user, "remote_docker." + action, node_id + "/" + container_id, "failed", {"error_code": exc.code})
        _raise(exc)


@router.get("/api/nodes/{node_id}/compose/projects")
def compose_projects(node_id: str, request: Request, user=Depends(require_role("viewer"))):
    try:
        return manager(request).compose_projects(node_id)
    except RemoteNodeError as exc:
        _raise(exc)


@router.post("/api/nodes/{node_id}/compose/actions")
def compose_action(node_id: str, body: ComposeActionInput, request: Request, user=Depends(require_role("admin"))):
    mgr = manager(request)
    try:
        result = mgr.compose_action(node_id, body.compose_file, body.action, body.confirm)
        _audit(mgr, user, "remote_compose." + body.action, node_id + "/" + body.compose_file, "accepted" if result.get("status") == "queued" else "success",
               {"operation": body.action, "node_id": node_id})
        return result
    except RemoteNodeError as exc:
        _audit(mgr, user, "remote_compose." + body.action, node_id, "failed", {"error_code": exc.code})
        _raise(exc)


@router.get("/api/nodes/{node_id}/files")
def file_list(node_id: str, path: str, request: Request, user=Depends(require_role("operator"))):
    mgr = manager(request)
    try:
        result = mgr.file_list(node_id, path)
        _audit(mgr, user, "ssh.file.list", node_id + "/" + path, "success", {"item_count": len(result.get("items", []))})
        return result
    except RemoteNodeError as exc:
        _audit(mgr, user, "ssh.file.list", node_id, "failed", {"error_code": exc.code})
        _raise(exc)


@router.get("/api/nodes/{node_id}/files/read")
def file_read(node_id: str, path: str, request: Request, user=Depends(require_role("operator"))):
    mgr = manager(request)
    try:
        result = mgr.file_read(node_id, path)
        _audit(mgr, user, "ssh.file.read", node_id + "/" + path, "success", {"file_size": result.get("size", 0)})
        return result
    except RemoteNodeError as exc:
        _audit(mgr, user, "ssh.file.read", node_id, "failed", {"error_code": exc.code})
        _raise(exc)


@router.post("/api/nodes/{node_id}/files/upload")
async def file_upload(node_id: str, request: Request, user=Depends(require_role("admin"))):
    mgr = manager(request)
    try:
        raw = await request.body()
        if len(raw) > 28 * 1024 * 1024:
            raise RemoteNodeError("remote_upload_too_large", "The upload request exceeds 28 MiB", 413)
        data = json.loads(raw.decode("utf-8"))
        path = str(data.get("path") or "")
        content = base64.b64decode(str(data.get("content_base64") or ""), validate=True)
        result = await asyncio.to_thread(mgr.file_upload, node_id, path, content)
        _audit(mgr, user, "ssh.file.upload", node_id + "/" + path, "success", {"file_size": len(content)})
        return result
    except RemoteNodeError as exc:
        _audit(mgr, user, "ssh.file.upload", node_id, "failed", {"error_code": exc.code})
        _raise(exc)
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail={"code": "invalid_upload_payload", "message": "The upload payload is invalid"}) from None


@router.post("/api/nodes/{node_id}/ssh/diagnose")
def diagnose_ssh(node_id: str, request: Request, user=Depends(require_role("operator"))):
    mgr = manager(request)
    try:
        result = mgr.diagnose_ssh(node_id)
        _audit(mgr, user, "ssh.diagnose", node_id, "success", {"code": result.get("code")})
        return result
    except RemoteNodeError as exc:
        _audit(mgr, user, "ssh.diagnose", node_id, "failed", {"error_code": exc.code})
        _raise(exc)


@router.post("/api/nodes/{node_id}/agent/rotate-secret")
def rotate_agent_secret(node_id: str, request: Request, user=Depends(require_role("admin"))):
    mgr = manager(request)
    try:
        result = mgr.rotate_agent_secret(node_id)
        _audit(mgr, user, "agent.secret.rotate", node_id, "success")
        return result
    except RemoteNodeError as exc:
        _audit(mgr, user, "agent.secret.rotate", node_id, "failed", {"error_code": exc.code})
        _raise(exc)


@router.get("/api/ssh-keys")
def list_ssh_keys(request: Request, user=Depends(require_role("admin"))):
    return {"items": manager(request).ssh_keys.list()}


@router.post("/api/ssh-keys")
def create_ssh_key(body: SSHKeyInput, request: Request, user=Depends(require_role("admin"))):
    mgr = manager(request)
    try:
        item = mgr.ssh_keys.generate(body.name, _actor(user))
        _audit(mgr, user, "ssh.key.generate", item["key_id"], "success", {"fingerprint": item["fingerprint"]})
        return item
    except RemoteNodeError as exc:
        _audit(mgr, user, "ssh.key.generate", body.name[:100], "failed", {"error_code": exc.code})
        _raise(exc)


@router.delete("/api/ssh-keys/{key_id}")
def delete_ssh_key(key_id: str, request: Request, user=Depends(require_role("admin"))):
    mgr = manager(request)
    try:
        mgr.ssh_keys.delete(key_id)
        _audit(mgr, user, "ssh.key.delete", key_id[:64], "success")
        return {"key_id": key_id, "deleted": True}
    except RemoteNodeError as exc:
        _audit(mgr, user, "ssh.key.delete", key_id[:64], "failed", {"error_code": exc.code})
        _raise(exc)


@router.post("/api/agents/enrollments")
def create_agent_enrollment(body: EnrollmentInput, request: Request, user=Depends(require_role("admin"))):
    mgr = manager(request)
    try:
        result = mgr.new_agent_enrollment(body.node_name, _actor(user), body.ttl_seconds)
        _audit(mgr, user, "agent.enrollment.create", result["enrollment_id"], "success", {"expires_at": result["expires_at"]})
        return result
    except RemoteNodeError as exc:
        _raise(exc)


async def _agent_body(request: Request, node_id: str | None = None):
    mgr = manager(request)
    raw = await request.body()
    if len(raw) > 1_000_000:
        raise HTTPException(status_code=413, detail={"code": "agent_request_too_large", "message": "Agent request exceeded 1 MiB"})
    try:
        payload = json.loads(raw.decode("utf-8")) if raw else {}
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=400, detail={"code": "invalid_agent_json", "message": "Agent request body must be JSON"}) from None
    if node_id:
        try:
            mgr.authenticate_agent(node_id, request.headers, request.method, request.url.path, raw)
        except RemoteNodeError as exc:
            _raise(exc)
    return mgr, payload


@router.post("/api/remote-agent/enroll")
async def agent_enroll(request: Request):
    mgr, payload = await _agent_body(request)
    try:
        return mgr.enroll_agent(str(payload.get("token") or ""), payload)
    except RemoteNodeError as exc:
        _raise(exc)


@router.post("/api/remote-agent/{node_id}/heartbeat")
async def agent_heartbeat(node_id: str, request: Request):
    mgr, payload = await _agent_body(request, node_id)
    try:
        return mgr.agent_heartbeat(node_id, payload)
    except RemoteNodeError as exc:
        _raise(exc)


@router.get("/api/remote-agent/{node_id}/jobs/next")
async def agent_next_job(node_id: str, request: Request):
    mgr = manager(request)
    try:
        mgr.authenticate_agent(node_id, request.headers, request.method, request.url.path, b"")
        job = mgr.agent_next_job(node_id)
        if job is None:
            return Response(status_code=204)
        return job
    except RemoteNodeError as exc:
        _raise(exc)


@router.post("/api/remote-agent/{node_id}/jobs/{job_id}/result")
async def agent_job_result(node_id: str, job_id: str, request: Request):
    mgr, payload = await _agent_body(request, node_id)
    try:
        return mgr.agent_finish_job(node_id, job_id, payload)
    except RemoteNodeError as exc:
        _raise(exc)


@router.get("/api/nodes/{node_id}/agent/jobs/{job_id}")
def get_agent_job(node_id: str, job_id: str, request: Request, user=Depends(require_role("operator"))):
    try:
        return manager(request).get_agent_job(node_id, job_id)
    except RemoteNodeError as exc:
        _raise(exc)


# Close code sent when the session has not re-entered its password recently.
TERMINAL_STEP_UP_REQUIRED = 4428


@router.websocket("/api/nodes/{node_id}/terminal")
async def ssh_terminal(websocket: WebSocket, node_id: str):
    token = websocket.cookies.get("qnap_session")
    db = getattr(websocket.app.state, "app_db", None)
    user = db.user_from_session(token) if db is not None and token else None
    if not user or user.get("role") != "admin" or user.get("must_change_password") or user.get("display_link_id"):
        await websocket.close(code=4401)
        return
    try:
        from app.services.security_center.middleware import allowed_origins_from_env, origin_check
        configured, invalid = allowed_origins_from_env()
        # A WebSocket handshake always carries Origin; without one it is not a browser page of ours.
        if invalid or not websocket.headers.get("origin") or origin_check(websocket.scope, configured)[0]:
            await websocket.close(code=4403)
            return
    except Exception:
        await websocket.close(code=4403)
        return

    if not db.session_elevated_until(token):
        # Accept first so the browser receives the custom close code.
        await websocket.accept()
        await websocket.close(code=TERMINAL_STEP_UP_REQUIRED)
        return

    sessions = getattr(websocket.app.state, "remote_terminal_sessions", set())
    if len(sessions) >= 5:
        await websocket.close(code=1013)
        return
    terminal_session_id = str(uuid.uuid4())
    sessions.add(terminal_session_id)
    mgr = getattr(websocket.app.state, "remote_node_manager", None)
    if mgr is None:
        sessions.discard(terminal_session_id)
        await websocket.close(code=1013)
        return
    connection = channel = None
    actor = _actor(user)
    line_buffer = ""
    session_started = int(time.time())
    last_input = time.monotonic()
    session_started_monotonic = time.monotonic()
    try:
        connection, channel = await asyncio.to_thread(mgr.open_terminal, node_id)
        await websocket.accept()
        _audit(mgr, user, "ssh.terminal.start", node_id, "success", {"session_id": hashlib.sha256(terminal_session_id.encode()).hexdigest()[:24]})

        async def send_output():
            while not channel.closed:
                if channel.recv_ready():
                    data = await asyncio.to_thread(channel.recv, 32768)
                    if not data:
                        break
                    await websocket.send_bytes(data)
                elif channel.exit_status_ready():
                    break
                else:
                    await asyncio.sleep(0.04)

        sender = asyncio.create_task(send_output())
        try:
            while not channel.closed and not sender.done():
                if time.monotonic() - last_input > 900 or time.monotonic() - session_started_monotonic > 3600:
                    break
                try:
                    message = await asyncio.wait_for(websocket.receive(), timeout=1.0)
                except asyncio.TimeoutError:
                    continue
                if message.get("type") == "websocket.disconnect":
                    break
                if message.get("bytes"):
                    data = message["bytes"]
                    last_input = time.monotonic()
                    await asyncio.to_thread(channel.send, data)
                    line_buffer += data.decode("utf-8", "replace")
                    while "\n" in line_buffer or "\r" in line_buffer:
                        match = re.search(r"[\r\n]", line_buffer)
                        line = line_buffer[:match.start()].strip()
                        line_buffer = line_buffer[match.end():].lstrip("\r\n")
                        if line:
                            command_name = re.match(r"[A-Za-z0-9_.+-]{1,40}", line)
                            mgr.audit(actor=actor, role="admin", action="ssh.terminal.command", target=node_id,
                                      result="submitted", detail={"command_name": command_name.group(0) if command_name else "redacted",
                                      "command_hash": hashlib.sha256(line.encode()).hexdigest(), "command_length": len(line)})
                    continue
                raw_text = message.get("text") or ""
                if not raw_text:
                    continue
                last_input = time.monotonic()
                try:
                    packet = json.loads(raw_text)
                except json.JSONDecodeError:
                    packet = {"type": "input", "data": raw_text}
                kind = packet.get("type") if isinstance(packet, dict) else "input"
                if kind == "resize":
                    cols = max(40, min(int(packet.get("cols", 120)), 300))
                    rows = max(10, min(int(packet.get("rows", 40)), 120))
                    channel.resize_pty(width=cols, height=rows)
                elif kind == "close":
                    break
                else:
                    data = str(packet.get("data", "")) if isinstance(packet, dict) else raw_text
                    if data:
                        await asyncio.to_thread(channel.send, data)
                        line_buffer += data
                        while "\n" in line_buffer or "\r" in line_buffer:
                            match = re.search(r"[\r\n]", line_buffer)
                            line = line_buffer[:match.start()].strip()
                            line_buffer = line_buffer[match.end():].lstrip("\r\n")
                            if line:
                                command_name = re.match(r"[A-Za-z0-9_.+-]{1,40}", line)
                                mgr.audit(actor=actor, role="admin", action="ssh.terminal.command",
                                          target=node_id, result="submitted",
                                          detail={"command_name": command_name.group(0) if command_name else "redacted",
                                                  "command_hash": hashlib.sha256(line.encode()).hexdigest(),
                                                  "command_length": len(line)})
        finally:
            sender.cancel()
            try:
                await sender
            except asyncio.CancelledError:
                pass
            except Exception:
                pass
    except (WebSocketDisconnect, RemoteNodeError):
        pass
    finally:
        if channel is not None:
            try:
                channel.close()
            except Exception:
                pass
        if connection is not None:
            connection.__exit__(None, None, None)
        try:
            mgr.audit(actor=actor, role="admin", action="ssh.terminal.end", target=node_id,
                      result="closed", detail={"duration_seconds": max(0, int(time.monotonic() - session_started_monotonic)),
                                                "session_id": hashlib.sha256(terminal_session_id.encode()).hexdigest()[:24]})
        except Exception:
            pass
        sessions.discard(terminal_session_id)
        try:
            await websocket.close()
        except Exception:
            pass
