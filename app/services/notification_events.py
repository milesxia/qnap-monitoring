from __future__ import annotations

from app.config import settings
from app.services.notification_manager import NotificationManager


async def publish_notification(app, event_type: str, payload: dict):
    """In-process event hook for scheduler, update, Compose and Agent modules."""
    service = getattr(app.state, "notification_manager", None)
    if service is None:
        service = NotificationManager(settings.app_db, settings.data_dir)
        app.state.notification_manager = service
    service.ensure_worker()
    return await service.emit(event_type, payload)
