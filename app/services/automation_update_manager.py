from __future__ import annotations

import asyncio
import copy
import logging
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any

from app.config import settings
from app.services.automation_update_store import AutomationUpdateStore, AutomationUpdateStoreError
from app.services.registry_mirrors import RegistryMirrorCatalog, RegistryMirrorError, pull_with_policy
from app.services.docker_update_engine_adapter import DockerUpdateEngineAdapter


logger = logging.getLogger(__name__)
_CONTAINER_ID_RE = re.compile(r"^[a-fA-F0-9]{12,64}$")
_IMAGE_ID_RE = re.compile(r"^sha256:[a-fA-F0-9]{64}$")


class AutomationUpdateError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _now() -> int:
    return int(time.time())


def _enabled(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


class AutomationUpdateManager:
    """Opt-in image updates and conservative recovery using the existing Docker task queue."""

    def __init__(self, store: AutomationUpdateStore, tasks: Any, engine: Any, *, poll_seconds: int = 30, mirror_catalog: RegistryMirrorCatalog | None = None):
        self.store = store
        self.tasks = tasks
        self.engine = DockerUpdateEngineAdapter(engine) if engine is not None else None
        self.mirror_catalog = mirror_catalog or RegistryMirrorCatalog(store.path)
        self.poll_seconds = max(15, min(int(poll_seconds), 120))
        self._stop = asyncio.Event()
        self._loop_task: asyncio.Task | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._update_lock = asyncio.Lock()
        self._state = "stopped"
        self._last_poll_at = 0
        self._last_error: str | None = None
        self._last_event_error: str | None = None

    @classmethod
    def from_app(cls, app: Any) -> "AutomationUpdateManager":
        config = getattr(app.state, "config", None)
        db_path = getattr(config, "app_db", settings.app_db)
        tasks = getattr(app.state, "docker_tasks", None)
        engine = getattr(app.state, "docker_engine", None)
        if tasks is None:
            raise AutomationUpdateError("task_queue_unavailable", "Persistent Docker task queue is not initialized", 503)
        try:
            poll = int(os.environ.get("QNAP_AUTOMATION_RECOVERY_POLL_SECONDS", "30"))
        except (TypeError, ValueError):
            poll = 30
        store = AutomationUpdateStore(Path(db_path))
        return cls(store, tasks, engine, poll_seconds=poll, mirror_catalog=RegistryMirrorCatalog(Path(db_path)))

    def register(self, tasks: Any | None = None) -> None:
        target = tasks or self.tasks
        target.register_handler("container.update", self._run_update)
        target.register_handler("image.pull_with_mirror", self._run_pull_with_mirror)

    async def start(self) -> None:
        if self._loop_task is not None and not self._loop_task.done():
            return
        self._loop = asyncio.get_running_loop()
        self._stop.clear()
        if self.engine is not None and getattr(self.engine, "enabled", False) and getattr(self.engine, "mutations_enabled", False):
            try:
                await asyncio.to_thread(self._recover_pending_plans)
                self._state = "running"
                self._last_error = None
            except Exception:
                self._state = "recovery_blocked"
                self._last_error = "interrupted_update_rollback_pending"
        else:
            self._state = "read_only" if self.engine is not None and getattr(self.engine, "enabled", False) else "disabled"
        self._loop_task = asyncio.create_task(self._run_loop(), name="qnap-automation-update-manager")

    async def stop(self) -> None:
        self._stop.set()
        task = self._loop_task
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._loop_task = None
        self._loop = None
        if self._state != "disabled":
            self._state = "stopped"

    def healthcheck(self) -> dict[str, Any]:
        return {
            "state": self._state,
            "running": self._loop_task is not None and not self._loop_task.done(),
            "poll_seconds": self.poll_seconds,
            "last_poll_at": self._last_poll_at,
            "last_error": self._last_error,
            "event_monitor": "available" if callable(getattr(self.engine, "container_events", None)) else "unavailable",
            "automatic_updates_default": False,
            "management_container_protected": True,
        }

    def _require_mutations(self) -> None:
        if self.engine is None or not getattr(self.engine, "enabled", False):
            raise AutomationUpdateError("docker_engine_disabled", "Docker Engine integration is disabled", 503)
        if not getattr(self.engine, "mutations_enabled", False):
            raise AutomationUpdateError("docker_mutations_disabled", "Container updates require QNAP_DOCKER_MUTATIONS_ENABLED=true", 409)
        required = ("inspect_container_for_recreate", "create_container_from_snapshot", "rename_container", "remove_container", "container_events")
        missing = [name for name in required if not callable(getattr(self.engine, name, None))]
        if missing:
            raise AutomationUpdateError("docker_update_api_unavailable", "Docker Engine update capabilities are unavailable", 503)

    def _inventory(self) -> list[dict[str, Any]]:
        if self.engine is None or not getattr(self.engine, "enabled", False):
            raise AutomationUpdateError("docker_engine_unavailable", "Docker Engine is not connected", 503)
        result = self.engine.list_containers(200)
        if not isinstance(result, dict) or result.get("truncated") or not isinstance(result.get("items"), list):
            raise AutomationUpdateError("container_inventory_incomplete", "Docker inventory is incomplete; update/recovery was blocked", 409)
        return result["items"]

    @staticmethod
    def _id(value: Any) -> str:
        text = str(value or "").strip().lower()
        if not _CONTAINER_ID_RE.fullmatch(text):
            raise AutomationUpdateError("invalid_container_id", "Container ID is invalid", 422)
        return text

    def _container(self, container_id: str) -> dict[str, Any]:
        safe_id = self._id(container_id)
        matches = [item for item in self._inventory() if str(item.get("id", item.get("container_id", ""))).lower() == safe_id]
        if len(matches) != 1:
            raise AutomationUpdateError("container_not_found_or_ambiguous", "Container is not present exactly once in the current inventory", 404)
        return matches[0]

    def _is_management(self, item: dict[str, Any], container_id: str) -> bool:
        name = str(item.get("name") or (item.get("names") or [""])[0]).lstrip("/").casefold()
        protected = {part.strip().lstrip("/").casefold() for part in os.environ.get("QNAP_MANAGEMENT_CONTAINER_NAMES", "qnap-monitoring").split(",") if part.strip()}
        host_id = os.environ.get("HOSTNAME", "").strip().lower()
        return name in protected or bool(host_id and len(host_id) >= 8 and container_id.lower().startswith(host_id))

    @staticmethod
    def _split_image_reference(reference: str) -> tuple[str, str | None]:
        value = str(reference or "").strip()
        if not value or value.startswith("sha256:") or "@sha256:" in value:
            raise AutomationUpdateError("digest_pinned_image", "Digest-pinned or image-ID references are immutable and are not auto-updated", 409)
        last_slash = value.rfind("/")
        last_colon = value.rfind(":")
        if last_colon > last_slash:
            return value[:last_colon], value[last_colon + 1:]
        return value, "latest"

    def _identity_key(self, container_id: str, item: dict[str, Any] | None = None) -> str | None:
        try:
            from app.storage.navigation_identity_db import NavigationIdentityStore
            store = NavigationIdentityStore(Path(settings.app_db))
            for binding in store.list_bindings(500):
                if str(binding.get("current_container_id", "")).lower() == container_id.lower():
                    return str(binding.get("identity_key") or "") or None
        except Exception:
            pass
        try:
            from app.services.navigation_identity import identity_from_item
            identity = identity_from_item(item or self._container(container_id))
            return str(identity.get("identity_key") or "") or None if identity else None
        except Exception:
            return None

    def _reconcile_policy_container_ids(self) -> None:
        try:
            inventory = self._inventory()
            from app.services.navigation_identity import identity_from_item
            by_identity: dict[str, list[str]] = {}
            for item in inventory:
                identity = identity_from_item(item)
                if not identity:
                    continue
                container_id = str(item.get("id", item.get("container_id", ""))).lower()
                if _CONTAINER_ID_RE.fullmatch(container_id):
                    by_identity.setdefault(str(identity.get("identity_key", "")), []).append(container_id)
            bindings_by_identity: dict[str, list[str]] = {}
            try:
                from app.storage.navigation_identity_db import NavigationIdentityStore
                identity_store = NavigationIdentityStore(Path(settings.app_db))
                for binding in identity_store.list_bindings(500):
                    key = str(binding.get("identity_key") or "")
                    bound_id = str(binding.get("current_container_id") or "").lower()
                    if key and _CONTAINER_ID_RE.fullmatch(bound_id):
                        bindings_by_identity.setdefault(key, []).append(bound_id)
            except Exception:
                bindings_by_identity = {}
            live_ids = {str(item.get("id", item.get("container_id", ""))).lower() for item in inventory}
            for policy in self.store.list_policies(enabled_only=True):
                old_id = str(policy.get("container_id", "")).lower()
                identity_key = str(policy.get("identity_key") or "")
                if not identity_key:
                    try:
                        current_item = next((item for item in inventory if str(item.get("id", item.get("container_id", ""))).lower() == old_id), None)
                        identity_key = self._identity_key(old_id, current_item) or ""
                        if identity_key:
                            self.store.update_policy_identity(old_id, identity_key)
                    except Exception:
                        identity_key = ""
                bound_matches = [value for value in bindings_by_identity.get(identity_key, []) if value in live_ids] if identity_key else []
                matches = bound_matches if len(bound_matches) == 1 else by_identity.get(identity_key, []) if identity_key else []
                if len(matches) == 1 and matches[0] != old_id:
                    self.store.update_policy_runtime(old_id, container_id=matches[0])
        except Exception:
            # An incomplete inventory must never rebind policies to a guessed container.
            return

    def save_policy(self, container_id: str, values: dict[str, Any]) -> dict[str, Any]:
        self._require_mutations()
        item = self._container(container_id)
        safe_id = self._id(container_id)
        if self._is_management(item, safe_id):
            raise AutomationUpdateError("management_container_protected", "QNAP Monitoring cannot be updated or auto-recovered by itself", 403)
        allowed = {
            "auto_update_enabled", "check_interval_seconds", "cleanup_old_image", "recovery_enabled",
            "recover_on_unhealthy", "recover_on_abnormal_exit", "recover_on_normal_exit",
            "recover_on_daemon_restart", "cpu_threshold_percent", "memory_threshold_percent",
            "threshold_consecutive_samples", "recovery_cooldown_seconds", "max_recovery_attempts", "mirror_id",
        }
        if set(values) - allowed:
            raise AutomationUpdateError("unknown_policy_fields", "Policy contains unsupported fields", 422)
        mirror_id = values.get("mirror_id")
        if mirror_id:
            try:
                self.mirror_catalog.get(str(mirror_id))
            except RegistryMirrorError as exc:
                raise AutomationUpdateError(exc.code, exc.message, exc.status_code) from exc
        check_interval = int(values.get("check_interval_seconds", 21600))
        if not 900 <= check_interval <= 604800:
            raise AutomationUpdateError("invalid_check_interval", "Update check interval must be 15 minutes to 7 days", 422)
        for key in ("cpu_threshold_percent", "memory_threshold_percent"):
            value = values.get(key)
            if value is not None and (not isinstance(value, (int, float)) or not 1 <= float(value) <= 100):
                raise AutomationUpdateError("invalid_resource_threshold", f"{key} must be between 1 and 100", 422)
        consecutive = int(values.get("threshold_consecutive_samples", 3))
        cooldown = int(values.get("recovery_cooldown_seconds", 300))
        attempts = int(values.get("max_recovery_attempts", 3))
        if not 2 <= consecutive <= 20 or not 60 <= cooldown <= 86400 or not 1 <= attempts <= 10:
            raise AutomationUpdateError("invalid_recovery_policy", "Recovery sample, cooldown or retry bounds are invalid", 422)
        if not bool(values.get("recovery_enabled", False)) and (values.get("cpu_threshold_percent") is not None or values.get("memory_threshold_percent") is not None):
            raise AutomationUpdateError("recovery_disabled", "Resource thresholds require recovery_enabled=true", 422)
        return self.store.upsert_policy(safe_id, values, self._identity_key(safe_id, item))

    def preview_update(self, container_id: str, mirror_id: str | None = None) -> dict[str, Any]:
        self._require_mutations()
        safe_id = self._id(container_id)
        item = self._container(safe_id)
        if self._is_management(item, safe_id):
            raise AutomationUpdateError("management_container_protected", "QNAP Monitoring cannot update itself", 403)
        state = str(item.get("state") or item.get("status") or "").lower()
        if state not in {"running", "restarting"}:
            raise AutomationUpdateError("container_not_running", "Only running containers can be updated automatically; stopped containers are left untouched", 409)
        snapshot = self.engine.inspect_container_for_recreate(safe_id)
        config = snapshot.get("config") if isinstance(snapshot.get("config"), dict) else {}
        image_reference = str(config.get("Image") or snapshot.get("image") or "").strip()
        repository, tag = self._split_image_reference(image_reference)
        old_image_id = str(snapshot.get("image_id") or snapshot.get("image") or item.get("image_id") or "")
        if not _IMAGE_ID_RE.fullmatch(old_image_id):
            raise AutomationUpdateError("old_image_id_unavailable", "The current image ID could not be verified; update was blocked", 409)
        try:
            old_image = self.engine.inspect_image(old_image_id)
            mirror = self.mirror_catalog.get(mirror_id) if mirror_id else None
            pulled = pull_with_policy(self.engine, self.mirror_catalog, f"{repository}:{tag}", mirror)
            pull = pulled.get("pull", {})
            new_image = pulled.get("image") or self.engine.inspect_image(f"{repository}:{tag}")
        except RegistryMirrorError as exc:
            raise AutomationUpdateError(exc.code, exc.message, exc.status_code) from exc
        except Exception as exc:
            raise AutomationUpdateError("image_update_check_failed", "The latest image could not be checked or pulled", 502) from exc
        new_image_id = str(new_image.get("id") or "")
        if not _IMAGE_ID_RE.fullmatch(new_image_id):
            raise AutomationUpdateError("new_image_id_unavailable", "The pulled image ID could not be verified", 502)
        if new_image_id == old_image_id:
            return {
                "update_available": False,
                "container_id": safe_id,
                "image_reference": image_reference,
                "current_image_id": old_image_id,
                "latest_image_id": new_image_id,
                "current_digests": old_image.get("digests", []),
                "latest_digests": new_image.get("digests", []),
                "mirror": pulled.get("mirror"),
                "reason": "already_current",
            }
        original_name = str(snapshot.get("name") or item.get("name") or "").lstrip("/")
        if not original_name or len(original_name) > 128 or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", original_name):
            raise AutomationUpdateError("invalid_container_name", "Container name is not safe for controlled recreation", 409)
        backup_name = f"qnap-update-backup-{safe_id[:12]}-{_now()}"
        plan = self.store.save_plan(
            container_id=safe_id,
            image_reference=image_reference,
            old_image_id=old_image_id,
            target_image_id=new_image_id,
            original_name=original_name,
            backup_name=backup_name,
            snapshot=snapshot,
            old_running=True,
            ttl_seconds=3600,
        )
        return {
            "update_available": True,
            "plan_id": plan["plan_id"],
            "container_id": safe_id,
            "container_name": original_name,
            "image_reference": image_reference,
            "current_image_id": old_image_id,
            "latest_image_id": new_image_id,
            "current_digests": old_image.get("digests", []),
            "latest_digests": new_image.get("digests", []),
            "downloaded_layers": pull.get("layer_count", 0),
            "mirror": pulled.get("mirror"),
            "expires_at": plan["expires_at"],
            "requires_confirmation": True,
            "data_rollback": False,
        }

    def pull_image_with_mirror(self, image_reference: str, mirror_id: str | None = None, on_progress=None) -> dict[str, Any]:
        self._require_mutations()
        try:
            mirror = self.mirror_catalog.get(mirror_id) if mirror_id else None
            return pull_with_policy(self.engine, self.mirror_catalog, image_reference, mirror, on_progress=on_progress)
        except RegistryMirrorError as exc:
            raise AutomationUpdateError(exc.code, exc.message, exc.status_code) from exc
        except Exception as exc:
            raise AutomationUpdateError("image_pull_failed", "Image pull failed", 502) from exc

    async def enqueue_pull_image_with_mirror(self, image_reference: str, mirror_id: str | None = None, *, requested_by: int | None = None) -> dict[str, Any]:
        self._require_mutations()
        if mirror_id:
            try:
                self.mirror_catalog.get(mirror_id)
            except RegistryMirrorError as exc:
                raise AutomationUpdateError(exc.code, exc.message, exc.status_code) from exc
        return await self.tasks.enqueue("image.pull_with_mirror", {"image_reference": str(image_reference)[:512], "mirror_id": mirror_id}, requested_by=requested_by)

    async def _run_pull_with_mirror(self, request: dict[str, Any], progress):
        await progress({"phase": "preparing", "percent": 1, "operation": "image.pull_with_mirror"})
        loop = asyncio.get_running_loop()
        def emit(update):
            try:
                asyncio.run_coroutine_threadsafe(progress(update), loop).result(timeout=3)
            except Exception:
                pass
        result = await asyncio.to_thread(self.pull_image_with_mirror, str(request.get("image_reference", "")), request.get("mirror_id"), emit)
        await progress({"phase": "completed", "percent": 100, "operation": "image.pull_with_mirror"})
        return result

    async def enqueue_update(self, plan_id: str, *, requested_by: int | None = None) -> dict[str, Any]:
        plan = self.store.get_plan(plan_id, decrypt=False)
        if plan is None:
            raise AutomationUpdateError("update_plan_not_found", "Update plan was not found", 404)
        if int(plan.get("expires_at", 0)) <= _now():
            raise AutomationUpdateError("update_plan_expired", "Update preview expired; create a new preview", 409)
        if plan.get("state") != "previewed":
            raise AutomationUpdateError("update_plan_not_pending", "Update plan is no longer pending", 409)
        if not self.store.mark_plan_queued(plan_id):
            raise AutomationUpdateError("update_plan_not_pending", "Update plan could not be queued", 409)
        try:
            task = await self.tasks.enqueue("container.update", {"plan_id": plan_id}, requested_by=requested_by)
        except Exception as exc:
            self.store.update_plan(plan_id, state="previewed", error_code="task_enqueue_failed")
            raise AutomationUpdateError("task_enqueue_failed", "Update task could not be added to the persistent queue", 503) from exc
        return task

    async def enqueue_updates(self, plan_ids: list[str], *, requested_by: int | None = None) -> dict[str, Any]:
        if not isinstance(plan_ids, list) or not plan_ids or len(plan_ids) > 100:
            raise AutomationUpdateError("invalid_batch_selection", "请选择 1～100 个待更新计划", 422)
        unique_ids = list(dict.fromkeys(str(value)[:64] for value in plan_ids))
        queued, failed = [], []
        for plan_id in unique_ids:
            try:
                queued.append({"plan_id": plan_id, "task": await self.enqueue_update(plan_id, requested_by=requested_by)})
            except Exception as exc:
                failed.append({"plan_id": plan_id, "code": getattr(exc, "code", "enqueue_failed"), "message": str(getattr(exc, "message", "更新任务提交失败"))[:240]})
        return {"queued": queued, "failed": failed, "queued_count": len(queued), "failed_count": len(failed), "partial": bool(queued and failed)}

    async def _run_update(self, request: dict[str, Any], progress):
        plan_id = str(request.get("plan_id", ""))
        async with self._update_lock:
            await progress({"phase": "preparing", "percent": 5, "operation": "container.update"})
            return await self._execute_update(plan_id, progress)

    async def _execute_update(self, plan_id: str, progress) -> dict[str, Any]:
        self._require_mutations()
        plan = self.store.get_plan(plan_id, decrypt=True)
        if plan is None or plan.get("state") not in {"queued", "previewed"}:
            raise AutomationUpdateError("update_plan_not_pending", "Update plan is not queued or has already been processed", 409)
        if int(plan.get("expires_at", 0)) <= _now():
            self.store.update_plan(plan_id, state="expired", error_code="update_plan_expired")
            raise AutomationUpdateError("update_plan_expired", "Update plan expired", 409)
        old_id = self._id(plan["container_id"])
        current_item = self._container(old_id)
        if self._is_management(current_item, old_id):
            raise AutomationUpdateError("management_container_protected", "QNAP Monitoring cannot update itself", 403)
        current_snapshot = self.engine.inspect_container_for_recreate(old_id)
        current_image_id = str(current_snapshot.get("image_id") or "")
        if current_image_id != plan["old_image_id"]:
            raise AutomationUpdateError("container_changed_since_preview", "Container image changed after preview; create a new update plan", 409)
        if str(current_snapshot.get("name", "")).lstrip("/") != plan["original_name"]:
            raise AutomationUpdateError("container_name_changed", "Container name changed after preview; update was blocked", 409)
        run_id = self.store.create_run(plan, "running")
        self.store.update_plan(plan_id, state="updating")
        old_renamed = False
        replacement_id: str | None = None
        try:
            await progress({"phase": "stopping_old", "percent": 20, "operation": "container.update"})
            await asyncio.to_thread(self.engine.stop_container, old_id)
            self.store.update_plan(plan_id, state="old_stopped")
            await asyncio.to_thread(self._detach_custom_networks, old_id, plan["snapshot"])
            await asyncio.to_thread(self.engine.rename_container, old_id, plan["backup_name"])
            old_renamed = True
            self.store.update_plan(plan_id, state="old_renamed")
            await progress({"phase": "creating_replacement", "percent": 45, "operation": "container.update"})
            created = await asyncio.to_thread(
                self.engine.create_container_from_snapshot,
                plan["snapshot"],
                plan["image_reference"],
                plan["original_name"],
                plan["target_image_id"],
            )
            replacement_id = self._id(created.get("id") if isinstance(created, dict) else created)
            self.store.update_plan(plan_id, state="replacement_created", replacement_container_id=replacement_id)
            await progress({"phase": "starting_replacement", "percent": 60, "operation": "container.update"})
            await asyncio.to_thread(self.engine.start_container, replacement_id)
            self.store.update_plan(plan_id, state="replacement_started")
            await self._wait_ready(replacement_id, 120)
            await progress({"phase": "verifying_identity", "percent": 80, "operation": "container.update"})
            self._rebind_navigation(old_id, replacement_id, plan)
            policy = self.store.get_policy(old_id)
            if policy:
                self.store.update_policy_runtime(old_id, container_id=replacement_id, last_update_at=_now(), failure_count=0, circuit_open=0, cooldown_until=0)
            retention = max(3600, min(int(os.environ.get("QNAP_AUTOMATION_UPDATE_BACKUP_RETENTION_SECONDS", "86400")), 604800))
            cleanup_after = _now() + retention
            # Keep the old stopped container as a rollback point for the retention window.
            # Removing a container never removes its named or bind-mounted data.
            self.store.update_plan(plan_id, state="completed", cleanup_after=cleanup_after)
            self.store.finish_run(run_id, "succeeded", container_id_after=replacement_id, detail={"old_container_id": old_id, "new_container_id": replacement_id, "old_container_retained_until": cleanup_after, "volumes_removed": False})
            await progress({"phase": "completed", "percent": 100, "operation": "container.update"})
            return {"status": "succeeded", "old_container_id": old_id, "new_container_id": replacement_id, "old_image_id": plan["old_image_id"], "new_image_id": plan["target_image_id"], "old_container_retained_until": cleanup_after, "volumes_removed": False}
        except Exception as exc:
            rollback_ok = await self._rollback_update(plan, old_id, replacement_id, old_renamed)
            if replacement_id:
                try:
                    self.store.update_policy_runtime(replacement_id, container_id=old_id)
                except Exception:
                    pass
            state = "rolled_back" if rollback_ok else "rollback_required"
            self.store.update_plan(plan_id, state=state, replacement_container_id=replacement_id, error_code=getattr(exc, "code", "update_failed"))
            policy_after_failure = self.store.get_policy(old_id)
            if policy_after_failure:
                failures = int(policy_after_failure.get("failure_count", 0)) + 1
                self.store.update_policy_runtime(old_id, failure_count=failures, cooldown_until=_now() + min(86400, 300 * (2 ** min(failures, 8))), circuit_open=int(failures >= 3))
            self.store.finish_run(run_id, "failed_rolled_back" if rollback_ok else "rollback_failed", container_id_after=old_id if rollback_ok else None, error_code=getattr(exc, "code", "update_failed"), detail={"rollback_succeeded": rollback_ok})
            if not rollback_ok:
                raise AutomationUpdateError("update_rollback_failed", "Update failed and automatic rollback could not be completed; manual intervention is required", 500) from exc
            raise AutomationUpdateError("container_update_failed_rolled_back", "Update failed; the previous container was restored", 502) from exc

    async def _wait_ready(self, container_id: str, timeout: int) -> None:
        deadline = time.monotonic() + max(10, min(int(timeout), 180))
        while time.monotonic() < deadline:
            item = await asyncio.to_thread(self.engine.inspect_container, container_id)
            state = item.get("state") if isinstance(item.get("state"), dict) else {}
            status = str(state.get("Status", state.get("status", ""))).lower()
            health = item.get("health") if isinstance(item.get("health"), dict) else {}
            health_status = str(health.get("status") or "").lower()
            if status == "running" and health_status in {"", "healthy", "none", "not_configured"}:
                return
            if health_status == "unhealthy" or status in {"dead", "exited"}:
                raise AutomationUpdateError("replacement_unhealthy", "Replacement container failed its health check", 502)
            await asyncio.sleep(2)
        raise AutomationUpdateError("replacement_readiness_timeout", "Replacement container did not become healthy before timeout", 504)

    def _detach_custom_networks(self, container_id: str, snapshot: dict[str, Any]) -> None:
        networking = snapshot.get("networking_config") if isinstance(snapshot.get("networking_config"), dict) else {}
        endpoints = networking.get("EndpointsConfig") if isinstance(networking.get("EndpointsConfig"), dict) else {}
        host_config = snapshot.get("host_config") if isinstance(snapshot.get("host_config"), dict) else {}
        mode = str(host_config.get("NetworkMode", "") or "").lower()
        if mode in {"host", "none"} or mode.startswith("container:"):
            return
        for network_name in list(endpoints)[:32]:
            if str(network_name).lower() in {"bridge", "host", "none"}:
                continue
            self.engine.disconnect_container_network(str(network_name), container_id)

    def _restore_custom_networks(self, container_id: str, snapshot: dict[str, Any]) -> None:
        networking = snapshot.get("networking_config") if isinstance(snapshot.get("networking_config"), dict) else {}
        endpoints = networking.get("EndpointsConfig") if isinstance(networking.get("EndpointsConfig"), dict) else {}
        host_config = snapshot.get("host_config") if isinstance(snapshot.get("host_config"), dict) else {}
        mode = str(host_config.get("NetworkMode", "") or "").lower()
        if mode in {"host", "none"} or mode.startswith("container:"):
            return
        current = self.engine.inspect_container_for_recreate(container_id)
        current_networking = current.get("networking_config") if isinstance(current.get("networking_config"), dict) else {}
        current_endpoints = current_networking.get("EndpointsConfig") if isinstance(current_networking.get("EndpointsConfig"), dict) else {}
        for network_name, endpoint_config in list(endpoints.items())[:32]:
            if str(network_name).lower() in {"bridge", "host", "none"} or network_name in current_endpoints:
                continue
            self.engine.connect_container_network_config(str(network_name), container_id, endpoint_config if isinstance(endpoint_config, dict) else {})

    async def _rollback_update(self, plan: dict[str, Any], old_id: str, replacement_id: str | None, old_renamed: bool) -> bool:
        try:
            if replacement_id:
                self._rebind_navigation(replacement_id, old_id, plan)
                await asyncio.to_thread(self.engine.remove_container, replacement_id)
            if old_renamed:
                await asyncio.to_thread(self.engine.rename_container, old_id, plan["original_name"])
                await asyncio.to_thread(self._restore_custom_networks, old_id, plan["snapshot"])
                await asyncio.to_thread(self.engine.start_container, old_id)
            else:
                # If the old container was only stopped, start it again.
                try:
                    await asyncio.to_thread(self.engine.start_container, old_id)
                except Exception:
                    pass
            item = await asyncio.to_thread(self.engine.inspect_container, old_id)
            state = item.get("state") if isinstance(item.get("state"), dict) else {}
            if str(state.get("Status", state.get("status", ""))).lower() != "running":
                return False
            return True
        except Exception:
            return False

    def _rebind_navigation(self, old_id: str, new_id: str, plan: dict[str, Any]) -> None:
        try:
            from app.storage.navigation_identity_db import NavigationIdentityStore
            store = NavigationIdentityStore(Path(settings.app_db))
            bindings = store.list_bindings(500)
            match = next((item for item in bindings if str(item.get("current_container_id", "")).lower() == old_id.lower()), None)
            if match:
                store.rebind_container(
                    match["card_id"], old_id, new_id,
                    reason="container_auto_update",
                    container_name=plan["original_name"],
                )
        except Exception as exc:
            # A mapped card must not silently detach. Raise so the container update rolls back.
            raise AutomationUpdateError("navigation_identity_rebind_failed", "Navigation identity could not be safely transferred; update was rolled back", 409) from exc

    def _cleanup_old_image(self, old_image_id: str, replacement_id: str) -> None:
        try:
            inventory = self._inventory()
            if any(str(item.get("image_id", "")) == old_image_id for item in inventory if str(item.get("id", "")) != replacement_id):
                return
            self.engine.remove_image(old_image_id)
        except Exception:
            # Image cleanup is optional and never makes a successful update fail.
            logger.warning("Old image cleanup was skipped")

    def _enqueue_from_worker(self, task_type: str, payload: dict[str, Any]) -> Any:
        coroutine = self.tasks.enqueue(task_type, payload, requested_by=None)
        loop = self._loop
        if loop is not None and loop.is_running():
            future = asyncio.run_coroutine_threadsafe(coroutine, loop)
            return future.result(timeout=15)
        return asyncio.run(coroutine)

    def _queue_recovery(self, policy: dict[str, Any], reason: str) -> bool:
        container_id = str(policy["container_id"])
        if not policy.get("recovery_enabled") or policy.get("manual_stopped") or policy.get("recovery_circuit_open"):
            return False
        now = _now()
        state = self.store.recovery_state(container_id)
        if now - int(state.get("last_recovery_at", 0)) < int(policy.get("recovery_cooldown_seconds", 300)):
            return False
        attempts = int(policy.get("recovery_attempts", 0)) + 1
        maximum = int(policy.get("max_recovery_attempts", 3))
        open_circuit = attempts >= maximum
        self.store.update_policy_runtime(container_id, recovery_attempts=attempts, recovery_circuit_open=int(open_circuit))
        self.store.set_recovery_state(container_id, last_recovery_at=now, last_reason=reason)
        try:
            # The existing persistent task queue serializes the restart with all other Docker mutations.
            self._enqueue_from_worker("container.restart", {"container_id": container_id, "timeout": 30, "automation_recovery_reason": reason})
            return True
        except Exception:
            logger.warning("Automatic recovery could not be queued for container %s", container_id[:12])
            return False

    def _process_events(self) -> None:
        events_method = getattr(self.engine, "container_events", None)
        if not callable(events_method):
            self._last_event_error = "docker_events_unavailable"
            return
        runtime = self.store.get_runtime()
        since = int(runtime.get("last_event_cursor", 0) or 0)
        until = _now()
        if since <= 0:
            since = max(0, until - 60)
        try:
            events = events_method(since, until)
            self._last_event_error = None
        except Exception:
            self._last_event_error = "docker_events_unavailable"
            return
        for event in events if isinstance(events, list) else []:
            if not isinstance(event, dict):
                continue
            action = str(event.get("Action") or event.get("status") or "").lower()
            event_type = str(event.get("Type") or event.get("type") or "").lower()
            if event_type == "daemon" or action in {"reload", "daemon_restart"}:
                for daemon_policy in self.store.list_policies(enabled_only=True):
                    if daemon_policy.get("recover_on_daemon_restart"):
                        self._queue_recovery(daemon_policy, "daemon_restart")
                continue
            actor = event.get("Actor") if isinstance(event.get("Actor"), dict) else {}
            attributes = actor.get("Attributes") if isinstance(actor.get("Attributes"), dict) else {}
            container_id = str(actor.get("ID") or event.get("id") or "").lower()
            if not _CONTAINER_ID_RE.fullmatch(container_id):
                continue
            policy = self.store.get_policy(container_id)
            if not policy:
                continue
            timestamp = int(event.get("time", event.get("timeNano", 0)) or 0)
            if timestamp > 10_000_000_000:
                timestamp //= 1_000_000_000
            if action == "stop":
                self.store.update_policy_runtime(container_id, manual_stopped=1, last_state="manual_stopped", last_seen_at=timestamp or until)
                continue
            if action == "start":
                self.store.update_policy_runtime(container_id, manual_stopped=0, last_state="running", last_seen_at=timestamp or until)
                continue
            if action == "unhealthy" or action == "health_status: unhealthy":
                if policy.get("recover_on_unhealthy"):
                    self._queue_recovery(policy, "unhealthy")
                continue
            if action in {"die", "oom"}:
                exit_code = attributes.get("exitCode")
                abnormal = action == "oom" or (exit_code not in (None, "0", 0))
                normal = exit_code in ("0", 0)
                if abnormal and policy.get("recover_on_abnormal_exit"):
                    self._queue_recovery(policy, "abnormal_exit")
                elif normal and policy.get("recover_on_normal_exit"):
                    self._queue_recovery(policy, "normal_exit")
        self.store.set_event_cursor(until)

    @staticmethod
    def _metric(stats: dict[str, Any], group: str, names: tuple[str, ...]) -> float | None:
        for name in names:
            value = stats.get(name)
            if isinstance(value, (int, float)):
                return float(value)
        value = stats.get(group)
        if isinstance(value, dict):
            for name in names:
                inner = value.get(name)
                if isinstance(inner, (int, float)):
                    return float(inner)
        return None

    def _poll_resource_recovery(self) -> None:
        for policy in self.store.list_policies(enabled_only=True):
            if not policy.get("recovery_enabled") or policy.get("manual_stopped") or policy.get("recovery_circuit_open"):
                continue
            cpu_limit = policy.get("cpu_threshold_percent")
            memory_limit = policy.get("memory_threshold_percent")
            if cpu_limit is None and memory_limit is None:
                continue
            container_id = str(policy["container_id"])
            try:
                result = self.engine.container_stats(container_id)
                stats = result.get("stats", {}) if isinstance(result, dict) else {}
                if not isinstance(stats, dict):
                    continue
                cpu = self._metric(stats, "cpu", ("cpu_percent", "percent", "usage_percent"))
                memory = self._metric(stats, "memory", ("memory_percent", "percent", "usage_percent"))
                state = self.store.recovery_state(container_id)
                cpu_count = int(state.get("consecutive_cpu", 0)) + 1 if cpu_limit is not None and cpu is not None and cpu >= float(cpu_limit) else 0
                mem_count = int(state.get("consecutive_memory", 0)) + 1 if memory_limit is not None and memory is not None and memory >= float(memory_limit) else 0
                self.store.set_recovery_state(container_id, consecutive_cpu=cpu_count, consecutive_memory=mem_count)
                required = int(policy.get("threshold_consecutive_samples", 3))
                if cpu_count >= required or mem_count >= required:
                    self._queue_recovery(policy, "resource_threshold")
                    self.store.set_recovery_state(container_id, consecutive_cpu=0, consecutive_memory=0)
            except Exception:
                continue

    def _poll_auto_updates(self) -> None:
        now = _now()
        for policy in self.store.list_policies(enabled_only=True):
            if not policy.get("auto_update_enabled") or policy.get("circuit_open") or now < int(policy.get("cooldown_until", 0)):
                continue
            if now - int(policy.get("last_check_at", 0)) < int(policy.get("check_interval_seconds", 21600)):
                continue
            container_id = str(policy["container_id"])
            self.store.update_policy_runtime(container_id, last_check_at=now)
            try:
                preview = self.preview_update(container_id, mirror_id=policy.get("mirror_id"))
                if preview.get("update_available"):
                    self.store.mark_plan_queued(preview["plan_id"])
                    try:
                        self._enqueue_from_worker("container.update", {"plan_id": preview["plan_id"]})
                    except Exception:
                        self.store.update_plan(preview["plan_id"], state="previewed", error_code="task_enqueue_failed")
                        raise
            except Exception as exc:
                failures = int(policy.get("failure_count", 0)) + 1
                cooldown = now + min(86400, 300 * (2 ** min(failures, 8)))
                circuit = failures >= 5
                self.store.update_policy_runtime(container_id, failure_count=failures, cooldown_until=cooldown, circuit_open=int(circuit))
                logger.warning("Automatic image update check failed for %s (%s)", container_id[:12], getattr(exc, "code", type(exc).__name__))

    def _poll_once(self) -> None:
        if self._state == "recovery_blocked":
            return
        if self.engine is None or not getattr(self.engine, "enabled", False):
            self._state = "disabled"
            return
        if not getattr(self.engine, "mutations_enabled", False):
            self._state = "read_only"
            return
        self._reconcile_policy_container_ids()
        self._process_events()
        if not self._last_event_error:
            self._poll_resource_recovery()
        self._cleanup_old_backups()
        self._poll_auto_updates()
        self._last_poll_at = _now()
        self._state = "degraded" if self._last_event_error else "running"
        self._last_error = self._last_event_error

    async def _run_loop(self) -> None:
        while not self._stop.is_set():
            try:
                await asyncio.to_thread(self._poll_once)
            except asyncio.CancelledError:
                raise
            except Exception:
                self._state = "degraded"
                self._last_error = "automation_update_poll_failed"
                logger.exception("Automation update/recovery poll failed")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.poll_seconds)
            except asyncio.TimeoutError:
                pass

    def reset_circuit(self, container_id: str) -> dict[str, Any]:
        safe_id = self._id(container_id)
        policy = self.store.get_policy(safe_id)
        if not policy:
            raise AutomationUpdateError("policy_not_found", "Automation policy was not found", 404)
        self.store.update_policy_runtime(safe_id, failure_count=0, circuit_open=0, recovery_attempts=0, recovery_circuit_open=0, cooldown_until=0)
        return self.store.get_policy(safe_id) or {}

    def _recover_pending_plans(self) -> None:
        self._require_mutations()
        self._recover_pending_plans_inner()
        self._cleanup_old_backups()

    def _recover_pending_plans_inner(self) -> None:
        # The store only returns non-terminal plans. The old container is kept until the replacement is healthy.
        for plan in self.store.list_pending_plans():
            old_id = str(plan.get("container_id", ""))
            replacement_id = plan.get("replacement_container_id")
            try:
                if replacement_id:
                    try:
                        self.engine.remove_container(replacement_id)
                    except Exception:
                        pass
                old = self.engine.inspect_container_for_recreate(old_id)
                current_name = str(old.get("name", "")).lstrip("/")
                if current_name != plan.get("original_name"):
                    self.engine.rename_container(old_id, str(plan["original_name"]))
                self._restore_custom_networks(old_id, plan.get("snapshot", {}))
                self.engine.start_container(old_id)
                self.store.update_plan(plan["plan_id"], state="rolled_back", error_code="process_interrupted")
            except Exception:
                self.store.update_plan(plan["plan_id"], state="rollback_required", error_code="startup_rollback_failed")

    def _cleanup_old_backups(self) -> None:
        for plan in self.store.list_cleanup_plans():
            old_id = str(plan.get("container_id", ""))
            try:
                backup = self.engine.inspect_container_for_recreate(old_id)
                if str(backup.get("name", "")).lstrip("/") != str(plan.get("backup_name", "")):
                    raise AutomationUpdateError("backup_container_identity_mismatch", "Stopped update backup no longer matches its recorded identity", 409)
                self.engine.remove_container(old_id)
                policy = self.store.get_policy(str(plan.get("replacement_container_id") or ""))
                if policy and policy.get("cleanup_old_image"):
                    self._cleanup_old_image(str(plan.get("old_image_id", "")), str(plan.get("replacement_container_id") or ""))
                self.store.update_plan(plan["plan_id"], state="backup_removed", cleanup_after=0)
            except Exception:
                # Retain the stopped backup if safe cleanup cannot be verified.
                logger.warning("Old container backup cleanup was deferred")
