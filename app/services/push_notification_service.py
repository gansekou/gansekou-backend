
import logging
from typing import Any
from uuid import UUID

from firebase_admin import messaging
from sqlalchemy.orm import Session

from app.models.device_session import DeviceSession
from app.services.firebase_service import initialize_firebase

logger = logging.getLogger(__name__)


def send_push_notification(
    db: Session,
    *,
    user_id: UUID,
    title: str,
    message: str,
    data: dict[str, Any] | None = None,
) -> dict[str, int]:
    """
    Envoie une notification push à tous les appareils actifs
    de l'utilisateur possédant un token FCM.
    """

    initialize_firebase()

    sessions = (
        db.query(DeviceSession)
        .filter(
            DeviceSession.user_id == user_id,
            DeviceSession.revoked.is_(False),
            DeviceSession.fcm_token.isnot(None),
        )
        .all()
    )

    sent = 0
    failed = 0

    # FCM exige des valeurs textuelles dans le champ data.
    fcm_data = {
        str(key): str(value)
        for key, value in (data or {}).items()
        if value is not None
    }

    for device_session in sessions:
        token = device_session.fcm_token

        if not token:
            continue

        notification = messaging.Message(
            notification=messaging.Notification(
                title=title,
                body=message,
            ),
            data=fcm_data,
            token=token,
        )

        try:
            messaging.send(notification)
            sent += 1

        except Exception:
            failed += 1
            logger.exception(
                "Échec envoi FCM pour la session %s",
                device_session.id,
            )

    return {
        "total_devices": len(sessions),
        "sent": sent,
        "failed": failed,
    }
