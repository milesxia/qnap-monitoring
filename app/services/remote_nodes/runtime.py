from __future__ import annotations

from contextlib import asynccontextmanager

from .key_safety import install_key_safety_hooks
from .task_audit import install_task_audit_hooks
from .manager import RemoteNodeManager


_INSTALL_MARKER = "_qnap_t07_remote_nodes_installed"


def install_remote_nodes(app, settings):
    if getattr(app.state, _INSTALL_MARKER, False):
        return {"installed": True, "already_installed": True}

    key_hooks = install_key_safety_hooks()
    task_hooks = install_task_audit_hooks(app)
    try:
        from app.api import security_center as security_center_api
        original_capabilities = security_center_api.capabilities_for
        def capabilities_with_task_audit(application):
            result = original_capabilities(application)
            audit = result.setdefault("audit", {})
            audit["async_job_completion"] = "docker_task_handler_wrappers" if task_hooks.get("installed") else "unavailable"
            audit["task_audit_hook"] = task_hooks
            audit["key_safety_hooks"] = key_hooks
            return result
        security_center_api.capabilities_for = capabilities_with_task_audit
    except Exception:
        pass
    previous_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def remote_lifespan(application):
        async with previous_lifespan(application) as state:
            manager = None
            try:
                manager = RemoteNodeManager(settings.data_dir, app=application)
                application.state.remote_node_manager = manager
                application.state.remote_node_manager_error = ""
                if not hasattr(application.state, "remote_terminal_sessions"):
                    application.state.remote_terminal_sessions = set()
                await manager.start()
            except Exception as exc:
                application.state.remote_node_manager = None
                application.state.remote_node_manager_error = type(exc).__name__
            try:
                yield state
            finally:
                if manager is not None:
                    await manager.stop()
                application.state.remote_node_manager = None

    app.router.lifespan_context = remote_lifespan
    setattr(app.state, _INSTALL_MARKER, True)
    app.state.remote_nodes_installation = {
        "key_safety_hooks": key_hooks,
        "task_audit_hooks": task_hooks,
        "agent_version": "1.0.0",
    }
    return {"installed": True, "key_safety_hooks": key_hooks, "task_audit_hooks": task_hooks}
