from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.schemas.notification import NotificationCreate, NotificationResponse
from app.crud.notification import notification
from app.core.security import get_current_user, require_roles
from app.core.websocket_manager import websocket_manager

from datetime import datetime, timezone

from app.models.device_session import DeviceSession
from app.schemas.device_session import (
    FCMTokenRegister,
    FCMTokenUnregister,
)
from app.services.push_notification_service import (
    send_push_notification_background,
)

router = APIRouter()


@router.post("/devices/register")
def register_fcm_device(
    payload: FCMTokenRegister,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    session = (
        db.query(DeviceSession)
        .filter(
            DeviceSession.user_id == current_user.id,
            DeviceSession.device_id == payload.device_id,
            DeviceSession.revoked.is_(False),
        )
        .first()
    )

    if not session:
        raise HTTPException(
            status_code=404,
            detail="Session de cet appareil introuvable ou révoquée",
        )

    # Un token FCM ne doit pas rester associé à une ancienne session.
    db.query(DeviceSession).filter(
        DeviceSession.fcm_token == payload.fcm_token,
        DeviceSession.id != session.id,
    ).update(
        {
            DeviceSession.fcm_token: None,
            DeviceSession.fcm_token_updated_at: None,
        },
        synchronize_session=False,
    )

    session.fcm_token = payload.fcm_token
    session.fcm_token_updated_at = datetime.now(timezone.utc)

    try:
        db.commit()
        db.refresh(session)
    except Exception:
        db.rollback()
        raise

    return {
        "success": True,
        "message": "Appareil enregistré pour les notifications",
    }


@router.post("/devices/unregister")
def unregister_fcm_device(
    payload: FCMTokenUnregister,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    query = db.query(DeviceSession).filter(
        DeviceSession.user_id == current_user.id,
        DeviceSession.device_id == payload.device_id,
    )

    # Empêche un ancien token de supprimer un token renouvelé.
    if payload.fcm_token:
        query = query.filter(
            DeviceSession.fcm_token == payload.fcm_token
        )

    session = query.first()

    if not session:
        return {
            "success": True,
            "message": "Aucun token actif à supprimer",
        }

    session.fcm_token = None
    session.fcm_token_updated_at = None

    try:
        db.commit()
    except Exception:
        db.rollback()
        raise

    return {
        "success": True,
        "message": "Notifications désactivées pour cet appareil",
    }


ADMIN_ROLES = ["ADMIN", "PROMOTEUR", "ADMINISTRATEUR"]



@router.post("/", response_model=NotificationResponse)
def create_notification(
    payload: NotificationCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user=Depends(require_roles(ADMIN_ROLES)),
):
    # 1. Création de la notification
    created = notification.create(db, payload)

    # 2. Validation obligatoire avant les tâches en arrière-plan
    try:
        db.commit()
        db.refresh(created)
    except Exception:
        db.rollback()
        raise

    # 3. Notification WebSocket
    background_tasks.add_task(
        websocket_manager.send_to_user,
        created.user_id,
        {
            "type": created.type or "NOTIFICATION",
            "title": created.title,
            "message": created.message,
            "notification_id": str(created.id),
        },
    )

    # 4. Notification push FCM
    background_tasks.add_task(
        send_push_notification_background,
        user_id=str(created.user_id),
        title=created.title,
        message=created.message,
        data={
            **(created.data or {}),
            "notification_id": str(created.id),
            "type": created.type or "NOTIFICATION",
        },
    )

    return created



@router.get("/", response_model=list[NotificationResponse])
def get_notifications(
    db: Session = Depends(get_db),
    current_user=Depends(require_roles(ADMIN_ROLES)),
):
    return notification.get_all(db)


@router.get("/me", response_model=list[NotificationResponse])
def get_my_notifications(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    return notification.get_by_user(db, current_user.id)


@router.get("/user/{user_id}", response_model=list[NotificationResponse])
def get_user_notifications(
    user_id: UUID,
    db: Session = Depends(get_db),
    current_user=Depends(require_roles(ADMIN_ROLES)),
):
    return notification.get_by_user(db, user_id)


@router.post("/{notification_id}/read", response_model=NotificationResponse)
def mark_notification_as_read(
    notification_id: UUID,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    db_notification = notification.get(db, notification_id)

    if not db_notification:
        raise HTTPException(status_code=404, detail="Notification introuvable")

    if current_user.role not in ADMIN_ROLES and db_notification.user_id != current_user.id:
        raise HTTPException(
            status_code=403,
            detail="Vous ne pouvez marquer comme lue que vos propres notifications",
        )

    return notification.mark_as_read(db, notification_id)


@router.get("/{notification_id}", response_model=NotificationResponse)
def get_notification(
    notification_id: UUID,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    db_notification = notification.get(db, notification_id)

    if not db_notification:
        raise HTTPException(status_code=404, detail="Notification introuvable")

    if current_user.role not in ADMIN_ROLES and db_notification.user_id != current_user.id:
        raise HTTPException(
            status_code=403,
            detail="Vous ne pouvez consulter que vos propres notifications",
        )

    return db_notification


@router.put("/{notification_id}", response_model=NotificationResponse)
def update_notification(
    notification_id: UUID,
    payload: NotificationCreate,
    db: Session = Depends(get_db),
    current_user=Depends(require_roles(ADMIN_ROLES)),
):
    db_notification = notification.get(db, notification_id)

    if not db_notification:
        raise HTTPException(status_code=404, detail="Notification introuvable")

    return notification.update(db, db_notification, payload)


@router.delete("/{notification_id}", response_model=NotificationResponse)
def delete_notification(
    notification_id: UUID,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    db_notification = notification.get(db, notification_id)

    if not db_notification:
        raise HTTPException(status_code=404, detail="Notification introuvable")

    if current_user.role not in ADMIN_ROLES and db_notification.user_id != current_user.id:
        raise HTTPException(
            status_code=403,
            detail="Vous ne pouvez supprimer que vos propres notifications",
        )

    return notification.delete(db, notification_id)
