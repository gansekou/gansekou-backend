
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session
from fastapi import BackgroundTasks

from app.models.notification import Notification
from app.core.websocket_manager import websocket_manager
from app.services.push_notification_service import (
    send_push_notification_background,
)


def create_user_notification(
    db: Session,
    *,
    user_id: UUID,
    title: str,
    message: str,
    type_: str,
    data: dict[str, Any] | None = None,
    language: str = "FR",
) -> Notification:
    """
    Crée une notification persistante pour un utilisateur.
    L'enregistrement sera validé par le commit de la route appelante.
    """
    notification = Notification(
        user_id=user_id,
        title=title,
        message=message,
        language="EN" if language == "EN" else "FR",
        type=type_,
        data=data or {},
    )

    db.add(notification)
    db.flush()

    return notification


def dispatch_user_notification(
    background_tasks: BackgroundTasks,
    notification: Notification,
) -> None:
    """
    Programme l'envoi WebSocket et FCM après validation
    de la transaction en base de données.
    """
    payload = {
        "type": notification.type or "NOTIFICATION",
        "title": notification.title,
        "message": notification.message,
        "notification_id": str(notification.id),
        **(notification.data or {}),
    }

    background_tasks.add_task(
        websocket_manager.send_to_user,
        notification.user_id,
        payload,
    )

    background_tasks.add_task(
        send_push_notification_background,
        user_id=str(notification.user_id),
        title=notification.title,
        message=notification.message,
        data=payload,
    )
