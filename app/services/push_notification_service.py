
import logging
from typing import Any
from uuid import UUID

from firebase_admin import messaging
from sqlalchemy.orm import Session

from app.models.device_session import DeviceSession
from app.services.firebase_service import initialize_firebase
from uuid import UUID
from app.database.session import SessionLocal

from firebase_admin._messaging_utils import UnregisteredError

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
    invalid_tokens = 0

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

        except UnregisteredError:
            failed += 1
            invalid_tokens += 1

            # Le token n'est plus reconnu par Firebase.
            # On le désactive sans révoquer la session utilisateur.
            device_session.fcm_token = None
            device_session.fcm_token_updated_at = None

            logger.warning(
                "Token FCM invalide désactivé pour la session %s",
                device_session.id,
            )

        except Exception:
            failed += 1

            logger.exception(
                "Échec envoi FCM pour la session %s",
                device_session.id,
            )

    if invalid_tokens > 0:
        db.commit()

    return {
        "total_devices": len(sessions),
        "sent": sent,
        "failed": failed,
    }

    return {
        "total_devices": len(sessions),
        "sent": sent,
        "failed": failed,
    }



def send_push_notification_background(
    *,
    user_id: str,
    title: str,
    message: str,
    data: dict[str, Any] | None = None,
) -> None:
    """
    Exécute l'envoi FCM avec sa propre session SQLAlchemy.
    La session de la requête HTTP n'est jamais réutilisée.
    """
    db = SessionLocal()

    try:
        result = send_push_notification(
            db,
            user_id=UUID(user_id),
            title=title,
            message=message,
            data=data,
        )

        logger.info(
            "Résultat FCM pour utilisateur %s : %s",
            user_id,
            result,
        )

    except Exception:
        db.rollback()
        logger.exception(
            "Erreur lors de l'envoi FCM à l'utilisateur %s",
            user_id,
        )

    finally:
        db.close()

