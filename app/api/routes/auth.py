from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

import logging

from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.database.session import get_db
from app.services.firebase_service import verify_firebase_token
from app.schemas.auth import (
    FirebaseLoginRequest,
    EmailRegisterRequest,
    AuthResponse,
    RefreshTokenRequest,
    RefreshTokenResponse,
)

from datetime import datetime, timezone
from app.schemas.user import UserCreate
from app.crud.user import user
from app.models.device_session import DeviceSession
from app.services.session_service import (
    create_refresh_token,
    hash_token,
    get_session_expiration,
)

router = APIRouter()

SELF_REGISTER_ROLES = {"ELEVE"}

logger = logging.getLogger(__name__)

def create_device_session(
    db: Session,
    user_id,
    device_id: str = "web",
    device_name: str | None = None,
    platform: str = "web",
):
    refresh_token = create_refresh_token()

    session = (
        db.query(DeviceSession)
        .filter(
            DeviceSession.user_id == user_id,
            DeviceSession.device_id == device_id,
        )
        .first()
    )

    if session:
        session.device_name = device_name
        session.platform = platform
        session.refresh_token_hash = hash_token(refresh_token)
        session.last_activity = datetime.now(timezone.utc)
        session.expires_at = get_session_expiration(30)
        session.revoked = False

    else:
        session = DeviceSession(
            user_id=user_id,
            device_id=device_id,
            device_name=device_name,
            platform=platform,
            refresh_token_hash=hash_token(refresh_token),
            expires_at=get_session_expiration(30),
            last_activity=datetime.now(timezone.utc),
            revoked=False,
        )

        db.add(session)

    db.flush()
    db.refresh(session)

    return refresh_token

def get_device_session_by_token(
    db: Session,
    refresh_token: str,
):
    token_hash = hash_token(refresh_token)

    return (
        db.query(DeviceSession)
        .filter(
            DeviceSession.refresh_token_hash == token_hash,
            DeviceSession.revoked == False,
        )
        .first()
    )

def validate_self_register_role(role: str):
    normalized_role = role.strip().upper()

    if normalized_role not in SELF_REGISTER_ROLES:
        raise HTTPException(
            status_code=403,
            detail="Ce rôle ne peut pas être choisi à l'inscription",
        )
    return normalized_role


@router.post("/firebase-login", response_model=AuthResponse)
def firebase_login(payload: FirebaseLoginRequest, db: Session = Depends(get_db)):
    try:
        decoded = verify_firebase_token(payload.id_token)
    except Exception:
        raise HTTPException(status_code=401, detail="Token Firebase invalide")

    firebase_uid = decoded.get("uid")
    email = decoded.get("email")
    name = decoded.get("name") or ""
    picture = decoded.get("picture")

    firebase_info = decoded.get("firebase", {})
    provider = firebase_info.get("sign_in_provider")

    existing_user = user.get_by_firebase_uid(db, firebase_uid)

    if existing_user:
        refresh_token = create_device_session(
            db,
            existing_user.id,
            device_id=payload.device_id or "unknown",
            device_name=payload.device_name,
            platform=payload.platform,
        )
        db.commit()
        db.refresh(existing_user)
        
        return {
            "access_type": "firebase",
            "is_new_user": False,
            "user": existing_user,
            "refresh_token": refresh_token,
        }

    existing_email = user.get_by_email(db, email) if email else None

    if existing_email:
    
        if existing_email.firebase_uid:
            if existing_email.firebase_uid != firebase_uid:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "EMAIL_ALREADY_LINKED",
                        "message": (
                            "Cette adresse email est déjà associée "
                            "à un autre compte GANSEKOU."
                        ),
                    },
                )
    
        else:
            existing_email.firebase_uid = firebase_uid
    
            if picture and not existing_email.profile_url:
                existing_email.profile_url = picture
    
            db.commit()
            db.refresh(existing_email)
    
        refresh_token = create_device_session(
            db,
            existing_email.id,
            device_id=payload.device_id or "unknown",
            device_name=payload.device_name,
            platform=payload.platform,
        )
        db.commit()
        db.refresh(existing_email)
    
        return {
            "access_type": "firebase",
            "is_new_user": False,
            "user": existing_email,
            "refresh_token": refresh_token,
        }
    social_providers = ["google.com", "facebook.com", "password"]

    if provider not in social_providers:
        raise HTTPException(
            status_code=403,
            detail="Compte introuvable. Veuillez créer un compte avant de vous connecter avec email/password.",
        )

    role = validate_self_register_role(payload.role)

    parts = name.split(" ", 1)
    prenom = parts[0] if len(parts) > 0 and parts[0] else "Utilisateur"
    nom = parts[1] if len(parts) > 1 else "GANSECOU"

    new_user_data = UserCreate(
        firebase_uid=firebase_uid,
        nom=nom,
        prenom=prenom,
        email=email,
        phone=None,
        role=role,
        preferred_language=payload.preferred_language,
    )

    new_user = user.create_user(db, new_user_data)

    if picture:
        new_user.profile_url = picture
        db.commit()
        db.refresh(new_user)
    
    
    refresh_token = create_device_session(
        db,
        new_user.id,
        device_id=payload.device_id or "unknown",
        device_name=payload.device_name,
        platform=payload.platform,
    )
    db.commit()
    db.refresh(new_user)
    
    
    return {
        "access_type": "firebase",
        "is_new_user": True,
        "user": new_user,
        "refresh_token": refresh_token,
    }


@router.post("/register-email", response_model=AuthResponse)
def register_email(
    payload: EmailRegisterRequest,
    db: Session = Depends(get_db),
):
    try:
        # ============================================================
        # 1. VÉRIFIER LE TOKEN FIREBASE
        # ============================================================

        try:
            decoded = verify_firebase_token(payload.id_token)

        except Exception:
            logger.exception(
                "Erreur de vérification du token Firebase "
                "pendant l'inscription"
            )

            raise HTTPException(
                status_code=401,
                detail={
                    "code": "INVALID_FIREBASE_TOKEN",
                    "message": (
                        "Votre session d'inscription est invalide "
                        "ou expirée. Veuillez réessayer."
                    ),
                },
            )

        firebase_uid = decoded.get("uid")
        firebase_email = decoded.get("email")

        if not firebase_uid:
            raise HTTPException(
                status_code=401,
                detail={
                    "code": "FIREBASE_UID_MISSING",
                    "message": (
                        "Impossible d'identifier votre compte Firebase."
                    ),
                },
            )

        if not firebase_email:
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "FIREBASE_EMAIL_MISSING",
                    "message": (
                        "Aucune adresse email n'est associée "
                        "à votre compte Firebase."
                    ),
                },
            )

        # Email provenant de Firebase = source de vérité
        email = firebase_email.strip().lower()

        logger.info(
            "Début inscription email firebase_uid=%s email=%s",
            firebase_uid,
            email,
        )

        # ============================================================
        # 2. VALIDATION DU RÔLE
        # ============================================================

        role = validate_self_register_role(payload.role)

        # ============================================================
        # 3. CHERCHER PAR FIREBASE UID
        # ============================================================

        existing_user = user.get_by_firebase_uid(
            db,
            firebase_uid,
        )

        if existing_user:
            logger.info(
                "Profil GANSEKOU existant trouvé "
                "firebase_uid=%s user_id=%s",
                firebase_uid,
                existing_user.id,
            )

            changed = False

            if not existing_user.nom and payload.nom.strip():
                existing_user.nom = payload.nom.strip()
                changed = True

            if not existing_user.prenom and payload.prenom.strip():
                existing_user.prenom = payload.prenom.strip()
                changed = True

            if not existing_user.phone and payload.phone:
                existing_user.phone = payload.phone.strip()
                changed = True

            if existing_user.genre is None and payload.genre:
                existing_user.genre = payload.genre
                changed = True

            if existing_user.age is None and payload.age is not None:
                existing_user.age = payload.age
                changed = True

            if changed:
                db.flush()

            refresh_token = create_device_session(
                db,
                existing_user.id,
                device_id=payload.device_id or "unknown",
                device_name=payload.device_name,
                platform=payload.platform,
            )

            # IMPORTANT :
            # sauvegarder les modifications et la session
            db.commit()
            db.refresh(existing_user)

            logger.info(
                "Profil existant récupéré avec succès "
                "user_id=%s",
                existing_user.id,
            )

            return {
                "access_type": "firebase",
                "is_new_user": False,
                "user": existing_user,
                "refresh_token": refresh_token,
            }

        # ============================================================
        # 4. CHERCHER PAR EMAIL
        # ============================================================

        existing_email = user.get_by_email(
            db,
            email,
        )

        if existing_email:

            # --------------------------------------------------------
            # Cas : utilisateur PostgreSQL existant mais non lié
            # --------------------------------------------------------

            if not existing_email.firebase_uid:

                existing_email.firebase_uid = firebase_uid

                db.flush()

                refresh_token = create_device_session(
                    db,
                    existing_email.id,
                    device_id=payload.device_id or "unknown",
                    device_name=payload.device_name,
                    platform=payload.platform,
                )

                # IMPORTANT
                db.commit()
                db.refresh(existing_email)

                logger.info(
                    "Profil PostgreSQL existant lié à Firebase "
                    "user_id=%s firebase_uid=%s",
                    existing_email.id,
                    firebase_uid,
                )

                return {
                    "access_type": "firebase",
                    "is_new_user": False,
                    "user": existing_email,
                    "refresh_token": refresh_token,
                }

            # --------------------------------------------------------
            # L'email est déjà lié à un autre Firebase UID
            # --------------------------------------------------------

            if existing_email.firebase_uid != firebase_uid:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "EMAIL_ALREADY_LINKED",
                        "message": (
                            "Cette adresse email est déjà associée "
                            "à un autre compte GANSEKOU."
                        ),
                    },
                )

            # Normalement ce cas est déjà couvert par la recherche
            # firebase_uid, mais on le traite proprement.
            refresh_token = create_device_session(
                db,
                existing_email.id,
                device_id=payload.device_id or "unknown",
                device_name=payload.device_name,
                platform=payload.platform,
            )

            db.commit()
            db.refresh(existing_email)

            return {
                "access_type": "firebase",
                "is_new_user": False,
                "user": existing_email,
                "refresh_token": refresh_token,
            }

        # ============================================================
        # 5. VÉRIFIER LE TÉLÉPHONE
        # ============================================================

        phone = payload.phone.strip() if payload.phone else None

        if phone:

            existing_phone = user.get_by_phone(
                db,
                phone,
            )

            if existing_phone:

                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "PHONE_ALREADY_EXISTS",
                        "message": (
                            "Ce numéro de téléphone est déjà utilisé "
                            "par un autre compte."
                        ),
                    },
                )

        # ============================================================
        # 6. CRÉER LE PROFIL GANSEKOU
        # ============================================================

        new_user_data = UserCreate(
            firebase_uid=firebase_uid,
            nom=payload.nom.strip(),
            prenom=payload.prenom.strip(),
            genre=payload.genre,
            email=email,
            phone=phone,
            age=payload.age,
            role=role,
            preferred_language=payload.preferred_language,
        )

        new_user = user.create_user(
            db,
            new_user_data,
        )

        db.flush()

        logger.info(
            "Utilisateur GANSEKOU créé en mémoire "
            "user_id=%s firebase_uid=%s",
            new_user.id,
            firebase_uid,
        )

        # ============================================================
        # 7. CRÉER LA SESSION
        # ============================================================

        refresh_token = create_device_session(
            db,
            new_user.id,
            device_id=payload.device_id or "unknown",
            device_name=payload.device_name,
            platform=payload.platform,
        )

        # ============================================================
        # 8. COMMIT FINAL
        # ============================================================

        db.commit()
        db.refresh(new_user)

        logger.info(
            "INSCRIPTION GANSEKOU RÉUSSIE "
            "user_id=%s firebase_uid=%s email=%s",
            new_user.id,
            firebase_uid,
            email,
        )

        return {
            "access_type": "firebase",
            "is_new_user": True,
            "user": new_user,
            "refresh_token": refresh_token,
        }

    # ================================================================
    # ERREURS VOLONTAIRES
    # ================================================================

    except HTTPException:
        raise

    # ================================================================
    # CONFLIT BASE DE DONNÉES
    # ================================================================

    except IntegrityError:

        db.rollback()

        logger.exception(
            "Conflit d'intégrité PostgreSQL pendant l'inscription"
        )

        raise HTTPException(
            status_code=409,
            detail={
                "code": "DATABASE_CONFLICT",
                "message": (
                    "Certaines informations sont déjà utilisées "
                    "par un autre compte."
                ),
            },
        )

    # ================================================================
    # ERREUR POSTGRESQL
    # ================================================================

    except SQLAlchemyError:

        db.rollback()

        logger.exception(
            "Erreur PostgreSQL pendant l'inscription"
        )

        raise HTTPException(
            status_code=500,
            detail={
                "code": "DATABASE_ERROR",
                "message": (
                    "Le serveur rencontre actuellement une difficulté "
                    "pour créer votre compte. Veuillez réessayer."
                ),
            },
        )

    # ================================================================
    # ERREUR INATTENDUE
    # ================================================================

    except Exception:

        db.rollback()

        logger.exception(
            "Erreur inattendue pendant l'inscription"
        )

        raise HTTPException(
            status_code=500,
            detail={
                "code": "REGISTRATION_ERROR",
                "message": (
                    "Une erreur inattendue est survenue pendant "
                    "la création de votre compte."
                ),
            },
        )

@router.post(
    "/refresh",
    response_model=RefreshTokenResponse
)
def refresh_session(
    payload: RefreshTokenRequest,
    db: Session = Depends(get_db),
):

    session = get_device_session_by_token(
        db,
        payload.refresh_token
    )

    if not session:
        raise HTTPException(
            status_code=401,
            detail="Session invalide ou expirée"
        )


    if session.expires_at:
        if session.expires_at < datetime.now(timezone.utc):
            session.revoked = True
            db.commit()

            raise HTTPException(
                status_code=401,
                detail="Session expirée"
            )


    # rotation du token
    new_refresh_token = create_refresh_token()

    session.refresh_token_hash = hash_token(
        new_refresh_token
    )
    session.expires_at = get_session_expiration(30)

    session.last_activity = datetime.now(timezone.utc)

    db.commit()


    current_user = user.get(
        db,
        session.user_id
    )


    if not current_user:
        raise HTTPException(
            status_code=404,
            detail="Utilisateur introuvable"
        )


    return {
        "access_type": "firebase",
        "user": current_user,
        "refresh_token": new_refresh_token,
    }

@router.post("/logout")
def logout(
    payload: RefreshTokenRequest,
    db: Session = Depends(get_db),
):
    session = get_device_session_by_token(
        db,
        payload.refresh_token
    )

    if session:
        session.revoked = True
        session.fcm_token = None
        session.fcm_token_updated_at = None

        db.commit()

    return {
        "message": "Déconnexion réussie"
    }
