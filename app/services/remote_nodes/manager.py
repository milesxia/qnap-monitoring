from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import math
import os
import re
import secrets
import time
from pathlib import Path
from typing import Any

from .protocol import redact_text, safe_agent_payload, validate_job, verify
from .ssh import SSHConnection, probe_host_key, safe_container_id, safe_project_name, sftp_list, sftp_read, sftp_upload
from .keys import SSHKeyVault
from .metrics import HOST_ARGV, RETENTION_SECONDS, HostSampler, parse_df, parse_proc, raw_from_agent, summary
from .store import RemoteNodeError, RemoteNodeStore
from app.services.loop_guard import LoopGuard

LOG = logging.getLogger("qnap.remote.nodes")
# How long an Agent secret is used before reminders start (0 = never); set in the Nodes page.
CREDENTIAL_DAYS_KEY = "remote_agent_credential_days"
CREDENTIAL_DAYS = (0, 90, 180, 365)
EXPIRY_NOTICE_DAYS = 14


# Read-only Agent jobs polled in the background; successes are not audited.
QUIET_JOB_TYPES = {"docker.list", "docker.stats"}


class RemoteNodeManager:
    def __init__(self, data_dir: str | Path, app=None):
        self.data_dir = Path(data_dir)
        self.store = RemoteNodeStore(self.data_dir)
        self.ssh_keys = SSHKeyVault(self.store)
        self.app = app
        self._worker: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self.sampler = HostSampler()
        self._housekeeping_at = 0
        self.monitor_seconds = 30
        self.loop_guard = LoopGuard(LOG, "Remote node monitor")

    async def start(self):
        if self._worker is None or self._worker.done():
            self._stop.clear()
            self._worker = asyncio.create_task(self._heartbeat_monitor_loop(), name="qnap-remote-node-manager")

    async def stop(self):
        self._stop.set()
        if self._worker is not None:
            self._worker.cancel()
            try:
                await self._worker
            except asyncio.CancelledError:
                pass
            self._worker = None

    def _monitor_once(self, now: int) -> None:
        for node in self.store.list_nodes():
            if node["transport"] == "agent" and node["enabled"] and not node["revoked_at"]:
                if now - int(node["last_seen_at"] or 0) > 120 and node.get("last_error_code") != "agent_heartbeat_timeout":
                    self.store.set_status(node["node_id"], "offline", "agent_heartbeat_timeout")
                    self.audit(actor="system:agent-monitor", role="system", action="agent.offline",
                               target=node["node_id"], result="offline", detail={"node_id": node["node_id"]})
                    self.notify("agent.offline", {"name": node["name"], "message": "Agent 超过 2 分钟没有心跳，已标记为离线。"})
        if now - self._housekeeping_at >= 3600:
            self._housekeeping_at = now
            try:
                self.store.prune_metrics(now - RETENTION_SECONDS)
                self._check_credential_age()
            except Exception:
                LOG.exception("Remote node housekeeping failed")

    async def _heartbeat_monitor_loop(self):
        while not self._stop.is_set():
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.monitor_seconds)
                continue
            except asyncio.TimeoutError:
                pass
            # One failed round (a locked database, say) must not end the monitor for good:
            # it also drives Agent offline detection, credential reminders and the notifier.
            try:
                await asyncio.to_thread(self._monitor_once, int(time.time()))
            except Exception as exc:
                self.loop_guard.failed(exc)
            service = getattr(getattr(self.app, "state", None), "notification_manager", None)
            if service is not None:
                service.ensure_worker()

    @staticmethod
    def _validate_roots(values: list[str] | None, default: list[str]) -> list[str]:
        roots = default if values is None else values
        if not isinstance(roots, list) or not roots or len(roots) > 32:
            raise RemoteNodeError("invalid_remote_roots", "At least one approved absolute path is required", 422)
        clean = []
        for value in roots:
            if not isinstance(value, str) or not value.startswith("/") or "\\" in value or "\x00" in value:
                raise RemoteNodeError("invalid_remote_roots", "Approved paths must be absolute POSIX paths", 422)
            parts = value.split("/")
            if any(part in {".", ".."} for part in parts):
                raise RemoteNodeError("invalid_remote_roots", "Path traversal is not allowed in approved roots", 422)
            normalized = os.path.normpath(value)
            if normalized.startswith("//"):
                normalized = "/" + normalized.lstrip("/")
            if normalized == "/" or normalized in {"/proc", "/sys", "/dev"}:
                raise RemoteNodeError("remote_root_too_broad", "The root, proc, sys and dev directories cannot be approved for file browsing", 422)
            if normalized not in clean:
                clean.append(normalized)
        return clean

    @staticmethod
    def _validate_docker_binary(value: str) -> str:
        text = str(value or "docker").strip()
        if not text or len(text) > 512 or "\x00" in text or any(ch.isspace() for ch in text):
            raise RemoteNodeError("invalid_docker_binary", "Docker CLI path must be a single executable path", 422)
        if not re.fullmatch(r"(?:[A-Za-z0-9_.-]+|/[A-Za-z0-9_./-]+)", text) or ".." in text.split("/"):
            raise RemoteNodeError("invalid_docker_binary", "Docker CLI path contains unsupported characters", 422)
        return text

    @staticmethod
    def _docker_argv(node: dict, *args: str) -> list[str]:
        return [RemoteNodeManager._validate_docker_binary(node.get("docker_binary") or "docker"), *args]

    def create_ssh_node(self, body: dict, actor: str) -> dict:
        name = str(body.get("name") or "").strip()
        host = str(body.get("host") or "").strip()
        username = str(body.get("username") or "").strip()
        try:
            port = int(body.get("port", 22))
        except (TypeError, ValueError):
            raise RemoteNodeError("invalid_ssh_port", "The SSH port must be an integer", 422) from None
        if not name or len(name) > 100 or not username or len(username) > 128:
            raise RemoteNodeError("invalid_ssh_node", "Node name and SSH username are required", 422)
        if not 1 <= port <= 65535:
            raise RemoteNodeError("invalid_ssh_port", "The SSH port must be between 1 and 65535", 422)
        from .ssh import validate_host
        host = validate_host(host)
        docker_binary = self._validate_docker_binary(body.get("docker_binary", "docker"))
        auth_method = str(body.get("auth_method") or "key")
        if auth_method not in {"key", "password", "key_or_password"}:
            raise RemoteNodeError("invalid_ssh_auth_method", "Use key, password or key_or_password authentication", 422)
        credentials = {
            "private_key": str(body.get("private_key") or ""),
            "passphrase": str(body.get("passphrase") or ""),
            "password": str(body.get("password") or ""),
        }
        if auth_method == "key" and not credentials["private_key"]:
            raise RemoteNodeError("ssh_private_key_required", "Private-key authentication requires a private key", 422)
        if auth_method == "password" and not credentials["password"]:
            raise RemoteNodeError("ssh_password_required", "Password authentication requires a password", 422)
        if not credentials["private_key"] and not credentials["password"]:
            raise RemoteNodeError("ssh_credentials_required", "Provide an SSH private key or password", 422)
        file_roots = self._validate_roots(body.get("file_roots"), ["/share/Container"])
        compose_roots = self._validate_roots(body.get("compose_roots"), ["/share/Container"])
        return self.store.create_ssh_node(name=name, host=host, port=port, username=username, docker_binary=docker_binary,
                                          auth_method=auth_method, credentials=credentials,
                                          mutations_enabled=bool(body.get("mutations_enabled", False)),
                                          file_roots=file_roots, compose_roots=compose_roots)

    def update_ssh_node(self, node_id: str, body: dict) -> dict:
        current = self.store.get_node(node_id, include_secret=True)
        if current is None or current["transport"] != "ssh":
            raise RemoteNodeError("node_not_found", "SSH node was not found", 404)
        credentials = None
        if any(k in body for k in ("private_key", "passphrase", "password")):
            credentials = {
                "private_key": str(body.get("private_key", current["credentials"].get("private_key", ""))),
                "passphrase": str(body.get("passphrase", current["credentials"].get("passphrase", ""))),
                "password": str(body.get("password", current["credentials"].get("password", ""))),
            }
        effective_credentials = credentials if credentials is not None else current["credentials"]
        effective_auth = str(body.get("auth_method", current["auth_method"]))
        if effective_auth == "key" and not effective_credentials.get("private_key"):
            raise RemoteNodeError("ssh_private_key_required", "Key authentication requires a private key", 422)
        if effective_auth == "password" and not effective_credentials.get("password"):
            raise RemoteNodeError("ssh_password_required", "Password authentication requires a password", 422)
        if effective_auth == "key_or_password" and not (effective_credentials.get("private_key") or effective_credentials.get("password")):
            raise RemoteNodeError("ssh_credentials_required", "Provide a private key or password", 422)
        file_roots = self._validate_roots(body.get("file_roots"), current["file_roots"]) if "file_roots" in body else None
        compose_roots = self._validate_roots(body.get("compose_roots"), current["compose_roots"]) if "compose_roots" in body else None
        docker_binary = self._validate_docker_binary(body["docker_binary"]) if "docker_binary" in body else None
        return self.store.update_ssh_credentials(node_id,
            name=str(body["name"]).strip() if "name" in body else None,
            username=str(body["username"]).strip() if "username" in body else None,
            docker_binary=docker_binary,
            auth_method=str(body["auth_method"]) if "auth_method" in body else None,
            credentials=credentials,
            mutations_enabled=bool(body["mutations_enabled"]) if "mutations_enabled" in body else None,
            file_roots=file_roots, compose_roots=compose_roots)

    def update_node(self, node_id: str, body: dict) -> dict:
        current = self.get_node(node_id)
        file_roots = self._validate_roots(body.get("file_roots"), current["file_roots"]) if "file_roots" in body else None
        compose_roots = self._validate_roots(body.get("compose_roots"), current["compose_roots"]) if "compose_roots" in body else None
        if current["transport"] == "ssh":
            return self.update_ssh_node(node_id, body)
        forbidden = {"username", "docker_binary", "auth_method", "private_key", "passphrase", "password"} & set(body)
        if forbidden:
            raise RemoteNodeError("agent_credential_field_invalid", "SSH credentials cannot be set on an Agent node", 422)
        return self.store.update_agent_node(node_id,
            name=str(body["name"]).strip() if "name" in body else None,
            mutations_enabled=bool(body["mutations_enabled"]) if "mutations_enabled" in body else None,
            file_roots=file_roots, compose_roots=compose_roots)

    def list_nodes(self):
        return [self._with_credential_age(node) for node in self.store.list_nodes()]

    def get_node(self, node_id: str):
        node = self.store.get_node(node_id)
        if node is None:
            raise RemoteNodeError("node_not_found", "Remote node was not found", 404)
        return self._with_credential_age(node)

    # ---- Agent credential age -------------------------------------------
    def credential_days(self) -> int:
        db = getattr(getattr(self.app, "state", None), "app_db", None)
        try:
            value = int((db.get_setting(CREDENTIAL_DAYS_KEY, "365") if db is not None else "365") or 365)
        except (TypeError, ValueError):
            value = 365
        return value if value in CREDENTIAL_DAYS else 365

    def set_credential_days(self, days: int) -> int:
        if days not in CREDENTIAL_DAYS:
            raise RemoteNodeError("credential_days_invalid", "Choose 90, 180 or 365 days, or 0 to turn reminders off", 422)
        db = getattr(getattr(self.app, "state", None), "app_db", None)
        if db is None:
            raise RemoteNodeError("settings_unavailable", "Settings are not available", 503)
        db.set_setting(CREDENTIAL_DAYS_KEY, str(days))
        return days

    def _with_credential_age(self, node: dict) -> dict:
        if node.get("transport") != "agent":
            return node
        now = int(time.time())
        rotated = int(node.get("agent_secret_rotated_at") or node.get("created_at") or now)
        node["credential_age_days"] = max(0, (now - rotated) // 86400)
        days = self.credential_days()
        if days:
            expires = rotated + days * 86400
            node["credential_expires_at"] = expires
            node["credential_days_left"] = math.ceil((expires - now) / 86400)
        else:
            node["credential_expires_at"] = None
            node["credential_days_left"] = None
        return node

    def _check_credential_age(self) -> None:
        now = int(time.time())
        for node in self.list_nodes():
            left = node.get("credential_days_left")
            if node.get("transport") != "agent" or not node.get("enabled") or node.get("revoked_at") or left is None:
                continue
            if left > EXPIRY_NOTICE_DAYS or now - int(node.get("expiry_warned_at") or 0) < 86400:
                continue
            message = (f"Agent 密钥还有 {left} 天到期，请在“节点”页面轮换密钥并更新 Agent 的配置。" if left > 0
                       else f"Agent 密钥已经到期 {-left} 天，请在“节点”页面轮换密钥并更新 Agent 的配置。")
            self.notify("agent.expiry_warning", {"name": node["name"], "message": message})
            self.store.set_expiry_warned(node["node_id"], now)
            self.audit(actor="system:agent-monitor", role="system", action="agent.expiry_warning", target=node["node_id"],
                       result="warned", detail={"node_id": node["node_id"], "expires_at": node.get("credential_expires_at")})

    # ---- notifications --------------------------------------------------
    def notify(self, event_type: str, payload: dict) -> None:
        """Queue a notification; delivery follows the notification rules."""
        state = getattr(self.app, "state", None)
        if state is None:
            return
        try:
            from app.services.notification_manager import NotificationManager, redact
            service = getattr(state, "notification_manager", None)
            if service is None:
                from app.config import settings
                service = NotificationManager(settings.app_db, settings.data_dir)
                state.notification_manager = service
            service.store.enqueue_event(event_type, redact(payload))
            service.ensure_worker()
        except Exception:
            LOG.exception("Could not queue the %s notification", event_type)

    # ---- host metrics -------------------------------------------------
    def _record(self, node_id: str, raw: dict) -> None:
        try:
            self.store.add_metrics(node_id, self.sampler.sample(node_id, raw))
        except Exception:
            LOG.exception("Could not store metrics for node %s", node_id)

    def _read_host(self, connection, node: dict) -> dict:
        host = connection.exec_argv(HOST_ARGV, timeout=10, max_bytes=300_000)
        raw = parse_proc(host["stdout"]) if host["exit_code"] == 0 else {}
        roots = node.get("compose_roots") or ["/"]
        df = connection.exec_argv(["df", "-kP", str(roots[0])], timeout=10, max_bytes=8_000)
        raw["disk"] = parse_df(df["stdout"]) if df["exit_code"] == 0 else None
        return raw

    def host_sample(self, node_id: str) -> None:
        node = self.get_node(node_id)
        if node["transport"] == "agent":
            return
        with self._ssh(node_id) as connection:
            raw = self._read_host(connection, node)
        self._record(node_id, raw)

    def node_metrics(self, node_id: str, hours: int = 6, refresh: bool = True) -> dict:
        node = self.get_node(node_id)
        hours = max(1, min(int(hours), 48))
        now = int(time.time())
        if refresh and node["transport"] != "agent":
            recent = self.store.metrics(node_id, now - 30, limit=1)
            if not recent:
                try:
                    self.host_sample(node_id)
                except RemoteNodeError as exc:
                    LOG.debug("Host sample for %s failed: %s", node_id, exc.code)
        points = self.store.metrics(node_id, now - hours * 3600)
        return {"node_id": node_id, "transport": node["transport"], "hours": hours, "points": points, "latest": summary(points)}

    def probe_node_host_key(self, node_id: str) -> dict:
        node = self.get_node(node_id)
        if node["transport"] != "ssh":
            raise RemoteNodeError("ssh_not_supported", "This node does not use SSH transport", 409)
        candidate = probe_host_key(node["host"], int(node["port"]))
        import base64
        self.store.save_host_key_candidate(node_id, candidate["key_type"], base64.b64decode(candidate["key_data"]), candidate["fingerprint"])
        return {"node_id": node_id, "key_type": candidate["key_type"], "fingerprint": candidate["fingerprint"],
                "expires_in_seconds": 300, "verification_required": True}

    def trust_node_host_key(self, node_id: str, fingerprint: str) -> dict:
        return self.store.trust_host_key(node_id, fingerprint)

    def _ssh(self, node_id: str) -> SSHConnection:
        node = self.store.get_node(node_id, include_secret=True)
        if node is None or not node["enabled"] or node["revoked_at"]:
            raise RemoteNodeError("node_unavailable", "Remote node is disabled or unavailable", 404)
        if node["transport"] != "ssh":
            raise RemoteNodeError("ssh_not_supported", "This node does not use SSH transport", 409)
        return SSHConnection(node)

    @staticmethod
    def _run(connection: SSHConnection, argv: list[str], timeout: float = 20.0, max_bytes: int = 1_000_000):
        result = connection.exec_argv(argv, timeout=timeout, max_bytes=max_bytes)
        if result["exit_code"] != 0:
            raise RemoteNodeError("remote_command_failed", "The remote operation failed; inspect the sanitized task result", 502)
        return result["stdout"]

    @staticmethod
    def _json_lines(raw: str) -> list[dict]:
        items = []
        for line in raw.splitlines()[:2000]:
            line = line.strip()
            if not line:
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                items.append(value)
        return items

    def test_ssh_node(self, node_id: str) -> dict:
        try:
            node = self.get_node(node_id)
            with self._ssh(node_id) as connection:
                version = connection.exec_argv(self._docker_argv(node, "version", "--format", "{{json .Server}}"), timeout=12, max_bytes=32768)
                docker_available = version["exit_code"] == 0
                docker_version = None
                if docker_available:
                    try:
                        docker_version = json.loads(version["stdout"] or "{}")
                    except json.JSONDecodeError:
                        docker_version = {"raw": version["stdout"][:1000]}
            self.store.set_status(node_id, "online")
            return {"ssh": "connected", "docker_available": docker_available, "docker_server": docker_version}
        except RemoteNodeError as exc:
            self.store.set_status(node_id, "error", exc.code)
            raise

    def docker_summary(self, node_id: str) -> dict:
        node = self.get_node(node_id)
        if node["transport"] == "agent":
            return self.create_agent_job(node_id, "docker.info", {})
        with self._ssh(node_id) as connection:
            raw = self._run(connection, self._docker_argv(node, "info", "--format", "{{json .}}"), timeout=20, max_bytes=256_000)
            try:
                info = json.loads(raw)
            except json.JSONDecodeError:
                raise RemoteNodeError("docker_info_invalid", "The remote Docker daemon returned invalid JSON", 502) from None
            containers = self._run(connection, self._docker_argv(node, "ps", "-a", "--format", "{{json .}}"), timeout=20, max_bytes=512_000)
            return {"node_id": node_id, "docker_info": safe_agent_payload(info), "containers": safe_agent_payload(self._json_lines(containers))}

    def docker_containers(self, node_id: str) -> dict:
        node = self.get_node(node_id)
        if node["transport"] == "agent":
            return self.create_agent_job(node_id, "docker.list", {})
        with self._ssh(node_id) as connection:
            raw = self._run(connection, self._docker_argv(node, "ps", "-a", "--no-trunc", "--format", "{{json .}}"), timeout=20, max_bytes=1_000_000)
        return {"node_id": node_id, "items": self._json_lines(raw)}

    def docker_status(self, node_id: str) -> dict:
        """State, CPU and memory of every container on an SSH node, over one connection."""
        node = self.get_node(node_id)
        if node["transport"] == "agent":
            raise RemoteNodeError("agent_uses_jobs", "Agent nodes report container status through jobs", 409)
        with self._ssh(node_id) as connection:
            # Host figures first: they are wanted even where Docker is missing.
            try:
                self._record(node_id, self._read_host(connection, node))
            except RemoteNodeError:
                pass
            raw = self._run(connection, self._docker_argv(node, "ps", "-a", "--no-trunc", "--format", "{{json .}}"), timeout=20, max_bytes=1_000_000)
            usage = connection.exec_argv(self._docker_argv(node, "stats", "--no-stream", "--no-trunc", "--format", "{{json .}}"),
                                         timeout=25, max_bytes=500_000)
        stats = self._json_lines(usage["stdout"]) if usage["exit_code"] == 0 else []
        return {"node_id": node_id, "items": self._json_lines(raw), "stats": stats}

    def docker_inspect(self, node_id: str, container: str) -> dict:
        container = safe_container_id(container)
        node = self.get_node(node_id)
        if node["transport"] == "agent":
            return self.create_agent_job(node_id, "docker.inspect", {"container": container})
        with self._ssh(node_id) as connection:
            raw = self._run(connection, self._docker_argv(node, "inspect", container), timeout=20, max_bytes=1_000_000)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            raise RemoteNodeError("docker_inspect_invalid", "The remote Docker daemon returned invalid JSON", 502) from None
        return {"node_id": node_id, "item": safe_agent_payload(data[0] if isinstance(data, list) and data else {})}

    def docker_logs(self, node_id: str, container: str, tail: int = 200) -> dict:
        container = safe_container_id(container)
        tail = max(1, min(int(tail), 1000))
        node = self.get_node(node_id)
        if node["transport"] == "agent":
            return self.create_agent_job(node_id, "docker.logs", {"container": container, "tail": tail})
        with self._ssh(node_id) as connection:
            raw = self._run(connection, self._docker_argv(node, "logs", "--timestamps", "--tail", str(tail), container), timeout=20, max_bytes=512_000)
        return {"node_id": node_id, "container": container, "logs": redact_text(raw[-512_000:], max_length=512_000)}

    def _require_remote_mutation(self, node: dict, confirm: bool):
        enabled = os.environ.get("QNAP_REMOTE_MUTATIONS_ENABLED", "false").lower() in {"1", "true", "yes", "on"}
        if not enabled or not node["mutations_enabled"]:
            raise RemoteNodeError("remote_mutations_disabled", "Remote Docker mutations require QNAP_REMOTE_MUTATIONS_ENABLED=true and node-level enablement", 409)
        if not confirm:
            raise RemoteNodeError("remote_confirmation_required", "Explicit confirmation is required for remote mutations", 409)

    def docker_action(self, node_id: str, container: str, action: str, confirm: bool) -> dict:
        container = safe_container_id(container)
        if action not in {"start", "stop", "restart", "pause", "unpause"}:
            raise RemoteNodeError("remote_action_invalid", "The requested Docker action is not allowed", 422)
        node = self.get_node(node_id)
        self._require_remote_mutation(node, confirm)
        if node["transport"] == "agent":
            return self.create_agent_job(node_id, "docker.action", {"container": container, "action": action})
        with self._ssh(node_id) as connection:
            self._run(connection, self._docker_argv(node, action, container), timeout=30, max_bytes=32768)
        return {"node_id": node_id, "container": container, "action": action, "status": "completed"}

    def compose_projects(self, node_id: str) -> dict:
        node = self.get_node(node_id)
        if node["transport"] == "agent":
            return self.create_agent_job(node_id, "compose.list", {})
        with self._ssh(node_id) as connection:
            raw = self._run(connection, self._docker_argv(node, "compose", "ls", "--format", "json"), timeout=20, max_bytes=512_000)
        try:
            items = json.loads(raw or "[]")
        except json.JSONDecodeError:
            raise RemoteNodeError("compose_list_invalid", "The remote Compose CLI returned invalid JSON", 502) from None
        return {"node_id": node_id, "items": items if isinstance(items, list) else []}

    def _compose_file(self, node: dict, compose_file: str) -> str:
        from .ssh import safe_remote_path
        path, root = safe_remote_path(compose_file, node["compose_roots"])
        return path

    def compose_action(self, node_id: str, compose_file: str, action: str, confirm: bool) -> dict:
        node = self.get_node(node_id)
        self._require_remote_mutation(node, confirm)
        if action not in {"up", "down", "restart", "pull"}:
            raise RemoteNodeError("compose_action_invalid", "The Compose action is not allowed", 422)
        path = self._compose_file(node, compose_file)
        if node["transport"] == "agent":
            return self.create_agent_job(node_id, "compose.action", {"compose_file": path, "action": action})
        with self._ssh(node_id) as connection:
            sftp = connection.open_sftp()
            try:
                from .ssh import _sftp_check_path
                _, root = __import__("app.services.remote_nodes.ssh", fromlist=["safe_remote_path"]).safe_remote_path(path, node["compose_roots"])
                info = _sftp_check_path(sftp, path, root)
                if info is None or not __import__("stat").S_ISREG(info.st_mode):
                    raise RemoteNodeError("compose_file_invalid", "The Compose file must be a regular file inside an approved root", 422)
            finally:
                sftp.close()
            argv = self._docker_argv(node, "compose", "-f", path)
            if action == "up":
                argv += ["up", "-d"]
            elif action == "down":
                argv += ["down"]  # Deliberately never pass --volumes.
            elif action == "restart":
                argv += ["restart"]
            else:
                argv += ["pull"]
            self._run(connection, argv, timeout=60, max_bytes=256_000)
        return {"node_id": node_id, "compose_file": path, "action": action, "status": "completed"}

    def file_list(self, node_id: str, path: str) -> dict:
        node = self.get_node(node_id)
        if node["transport"] != "ssh":
            raise RemoteNodeError("ssh_file_browser_unavailable", "The file browser requires an SSH connection", 409)
        with self._ssh(node_id) as connection:
            sftp = connection.open_sftp()
            try:
                return sftp_list(sftp, path, node["file_roots"])
            except RemoteNodeError:
                raise
            except Exception as exc:
                raise RemoteNodeError("remote_file_list_failed", "The remote directory could not be listed", 502) from exc
            finally:
                sftp.close()

    def file_read(self, node_id: str, path: str) -> dict:
        node = self.get_node(node_id)
        if node["transport"] != "ssh":
            raise RemoteNodeError("ssh_file_browser_unavailable", "The file browser requires an SSH connection", 409)
        with self._ssh(node_id) as connection:
            sftp = connection.open_sftp()
            try:
                return sftp_read(sftp, path, node["file_roots"])
            except RemoteNodeError:
                raise
            except Exception as exc:
                raise RemoteNodeError("remote_file_read_failed", "The remote file could not be read", 502) from exc
            finally:
                sftp.close()

    def file_upload(self, node_id: str, path: str, content: bytes) -> dict:
        node = self.get_node(node_id)
        if node["transport"] != "ssh":
            raise RemoteNodeError("ssh_file_browser_unavailable", "The file browser requires an SSH connection", 409)
        with self._ssh(node_id) as connection:
            sftp = connection.open_sftp()
            try:
                return sftp_upload(sftp, path, node["file_roots"], content)
            except RemoteNodeError:
                raise
            except Exception as exc:
                raise RemoteNodeError("remote_file_upload_failed", "The remote file upload failed", 502) from exc
            finally:
                sftp.close()

    def diagnose_ssh(self, node_id: str) -> dict:
        node = self.get_node(node_id)
        if node["transport"] != "ssh":
            raise RemoteNodeError("ssh_diagnose_unavailable", "Only SSH nodes can be diagnosed", 409)
        from .ssh import diagnose_tcp
        return {"node_id": node_id, "host": node["host"], "port": int(node["port"]), **diagnose_tcp(node["host"], int(node["port"]))}

    def open_terminal(self, node_id: str):
        connection = self._ssh(node_id)
        connection.__enter__()
        try:
            channel = connection.transport.open_session(timeout=10)
            channel.get_pty(term="xterm-256color", width=120, height=40)
            channel.invoke_shell()
            return connection, channel
        except Exception as exc:
            connection.__exit__(None, None, None)
            raise RemoteNodeError("ssh_terminal_open_failed", "The SSH terminal could not be opened", 502) from exc

    def new_agent_enrollment(self, node_name: str, actor: str, ttl_seconds: int = 900) -> dict:
        name = str(node_name or "").strip()
        if not name or len(name) > 100:
            raise RemoteNodeError("invalid_node_name", "The Agent node name is required", 422)
        return self.store.create_enrollment(name, actor, ttl_seconds)

    def enroll_agent(self, token: str, payload: dict) -> dict:
        if not isinstance(token, str) or len(token) < 32 or len(token) > 256:
            raise RemoteNodeError("enrollment_invalid", "The enrollment token is invalid", 401)
        return self.store.consume_enrollment(token,
            hostname=str(payload.get("hostname") or "remote-host")[:120],
            platform=str(payload.get("platform") or "unknown")[:120],
            architecture=str(payload.get("architecture") or "unknown")[:80],
            version=str(payload.get("version") or "unknown")[:80],
            capabilities=list(payload.get("capabilities") or [])[:100],
            telemetry=safe_agent_payload(payload.get("telemetry") or {}))

    def authenticate_agent(self, node_id: str, headers, method: str, path: str, body: bytes) -> bool:
        current, pending = self.store.agent_secrets(node_id)
        timestamp = headers.get("x-qnap-agent-timestamp", "")
        nonce = headers.get("x-qnap-agent-nonce", "")
        signature = headers.get("x-qnap-agent-signature", "")
        valid_current = bool(current) and verify(current, signature, timestamp, nonce, method, path, body)
        valid_pending = bool(pending) and verify(pending, signature, timestamp, nonce, method, path, body)
        if not (valid_current or valid_pending):
            raise RemoteNodeError("agent_signature_invalid", "The Agent request signature is invalid or expired", 401)
        try:
            issued = int(timestamp)
        except ValueError:
            raise RemoteNodeError("agent_timestamp_invalid", "The Agent timestamp is invalid", 401) from None
        if not self.store.accept_nonce(node_id, nonce, issued):
            raise RemoteNodeError("agent_replay_rejected", "The Agent request nonce was already used", 409)
        if valid_pending:
            self.store.promote_pending_agent_secret(node_id)
        return True

    def agent_heartbeat(self, node_id: str, payload: dict) -> dict:
        before = self.store.get_node(node_id)
        self.store.heartbeat(node_id,
            version=str(payload.get("version") or "unknown"),
            platform=str(payload.get("platform") or "unknown"),
            architecture=str(payload.get("architecture") or "unknown"),
            capabilities=list(payload.get("capabilities") or [])[:100],
            telemetry=safe_agent_payload(payload.get("telemetry") or {}))
        telemetry = payload.get("telemetry") if isinstance(payload.get("telemetry"), dict) else {}
        self._record(node_id, raw_from_agent(telemetry))
        if before is None or before.get("status") != "online":
            self.audit(actor="remote-agent:" + node_id, role="system", action="agent.online",
                       target=node_id, result="online", detail={"node_id": node_id, "agent_version": str(payload.get("version") or "")[:80]})
            if before is not None and before.get("status") == "offline":
                self.notify("agent.online", {"name": before.get("name", node_id), "message": "Agent 恢复连接。"})
        return {"ok": True, "server_time": int(time.time()), "poll_seconds": 5}

    def agent_next_job(self, node_id: str) -> dict | None:
        return self.store.claim_agent_job(node_id)

    def agent_finish_job(self, node_id: str, job_id: str, payload: dict) -> dict:
        result = safe_agent_payload(payload.get("result") or {})
        finished = self.store.finish_agent_job(node_id, job_id, success=bool(payload.get("success")),
                                               result=result, error_code=str(payload.get("error_code") or "")[:100])
        job = self.store.get_agent_job(node_id, job_id) or {}
        if job.get("job_type") in QUIET_JOB_TYPES and finished["status"] == "succeeded":
            # Container lists and usage polled for the home page are routine reads.
            return finished
        self.audit(actor="remote-agent:" + node_id, role="system",
                   action="agent.job." + finished["status"], target=node_id, result=finished["status"],
                   detail={"node_id": node_id, "job_id": job_id, "job_type": job.get("job_type", "")})
        return finished

    def create_agent_job(self, node_id: str, job_type: str, payload: dict) -> dict:
        clean = validate_job(job_type, payload)
        return self.store.create_agent_job(node_id, job_type, clean)

    def get_agent_job(self, node_id: str, job_id: str) -> dict:
        value = self.store.get_agent_job(node_id, job_id)
        if value is None:
            raise RemoteNodeError("agent_job_not_found", "The Agent job was not found", 404)
        return value

    def rotate_agent_secret(self, node_id: str) -> dict:
        secret = secrets.token_urlsafe(48)
        expires = self.store.set_pending_agent_secret(node_id, secret)
        return {"node_id": node_id, "new_secret": secret, "expires_at": expires,
                "note": "Update the Agent's local config; the new secret becomes active on its first valid signed request."}

    def revoke_node(self, node_id: str) -> dict:
        if not self.store.revoke(node_id):
            raise RemoteNodeError("node_not_found", "Remote node was not found", 404)
        return {"node_id": node_id, "revoked": True}

    def audit(self, *, actor: str, role: str, action: str, target: str, result: str, detail: dict | None = None):
        try:
            center = getattr(getattr(self.app, "state", None), "security_center", None)
            store = getattr(center, "store", None)
            if store is not None:
                store.audit(actor=actor, role=role, node="remote", action=action, target=target,
                            request_id="", result=result, detail=detail or {})
        except Exception:
            # Auditing must never expose secrets or interrupt a completed remote operation.
            pass
