"""Génération quotidienne de cinq campagnes Telegram."""

import logging
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import or_, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.marketing_campaign import MarketingCampaign
from app.services import marketing_campaign_content
from app.services.marketing_campaign_service import allowed_destination, content_hash

logger = logging.getLogger("uvicorn.error")
LOCAL_TZ = ZoneInfo("Africa/Douala")
SLOTS = ((6, 30), (9, 30), (12, 30), (16, 30), (19, 30))
SCHOOL_CLASSES = (
    "Terminale C", "Terminale D", "Terminale A4",
    "Première C", "Première D", "Première A4", "Troisième",
)
SLOT_GRACE = timedelta(hours=24)
CATCHUP_INTERVAL = timedelta(minutes=30)
RESERVATION_TIMEOUT = timedelta(minutes=15)
GENERATION_RETRY_DELAY = timedelta(minutes=5)
MAX_GENERATION_ATTEMPTS = 3
PREMIUM_SLOT_INDEX = 4
LOCK_ID = 731904205


def _slot_datetime(day, hour, minute):
    return datetime.combine(day, time(hour, minute), tzinfo=LOCAL_TZ)


def _class_for_slot(day, slot_index):
    offset = day.timetuple().tm_yday - 1
    return SCHOOL_CLASSES[(offset * len(SLOTS) + slot_index) % len(SCHOOL_CLASSES)]


def _scheduled_at_for_slot(db: Session, day, slot_local, now: datetime, marker: str):
    """Échelonne les créneaux récupérés après une interruption."""
    # Tout créneau déjà passé entre dans la file de rattrapage :
    # même un retard inférieur à une heure ne doit pas dépasser les créneaux antérieurs.
    local_day = now.astimezone(LOCAL_TZ).date()
    yesterday_prefix = f"AUTO_TG:{local_day - timedelta(days=1):%Y%m%d}:%"
    today_prefix = f"AUTO_TG:{local_day:%Y%m%d}:%"
    previous = (
        db.query(MarketingCampaign)
        .filter(
            or_(
                MarketingCampaign.title.like(yesterday_prefix),
                MarketingCampaign.title.like(today_prefix),
            ),
            MarketingCampaign.title != marker,
            MarketingCampaign.status.in_(("SCHEDULED", "SENDING", "SENT", "UNCERTAIN")),
        )
        .order_by(MarketingCampaign.scheduled_at.desc().nullslast())
        .first()
    )
    previous_at = (previous.scheduled_at or previous.sent_at) if previous else None
    candidate = now
    if previous_at:
        if previous_at.tzinfo is None:
            previous_at = previous_at.replace(tzinfo=timezone.utc)
        candidate = max(candidate, previous_at + CATCHUP_INTERVAL)
    return candidate


async def ensure_daily_campaigns(db: Session, now: datetime | None = None) -> int:
    if not settings.MARKETING_DAILY_AUTOPUBLISH_ENABLED:
        return 0

    now = now or datetime.now(timezone.utc)
    local_now = now.astimezone(LOCAL_TZ)
    created = 0

    # La veille est aussi examinée pour récupérer une interruption autour de minuit.
    for day in (local_now.date() - timedelta(days=1), local_now.date()):
        for index, (hour, minute) in enumerate(SLOTS):
            slot_local = _slot_datetime(day, hour, minute)
            age = local_now - slot_local
            if age < timedelta(0) or age > SLOT_GRACE:
                continue

            marker = f"AUTO_TG:{day:%Y%m%d}:{hour:02d}{minute:02d}"

            locked = db.execute(
                text("SELECT pg_try_advisory_xact_lock(:lock_id)"),
                {"lock_id": LOCK_ID},
            ).scalar()
            if not locked:
                db.rollback()
                continue

            campaign = (
                db.query(MarketingCampaign)
                .filter(MarketingCampaign.title == marker)
                .with_for_update()
                .first()
            )

            retry_stale_draft = bool(
                campaign and campaign.status == "DRAFT"
                and campaign.attempt_count < MAX_GENERATION_ATTEMPTS
                and campaign.claimed_at
                and campaign.claimed_at < now - RESERVATION_TIMEOUT
            )
            retry_failed_generation = bool(
                campaign and campaign.status == "FAILED"
                and campaign.content is None
                and campaign.attempt_count < MAX_GENERATION_ATTEMPTS
                and campaign.claimed_at
                and campaign.claimed_at < now - GENERATION_RETRY_DELAY
            )

            if (
                campaign and campaign.status == "DRAFT"
                and campaign.attempt_count >= MAX_GENERATION_ATTEMPTS
                and campaign.claimed_at
                and campaign.claimed_at < now - RESERVATION_TIMEOUT
            ):
                campaign.status = "FAILED"
                campaign.claimed_at = None
                campaign.last_error = (
                    f"Génération abandonnée après {MAX_GENERATION_ATTEMPTS} tentatives."
                )
                db.commit()
                continue

            if campaign and not (retry_stale_draft or retry_failed_generation):
                db.commit()
                continue

            if campaign is None:
                campaign = MarketingCampaign(
                    title=marker, language="fr", destination=allowed_destination(),
                    status="DRAFT", claimed_at=now, attempt_count=1,
                )
                db.add(campaign)
            else:
                campaign.status = "DRAFT"
                campaign.claimed_at = now
                campaign.attempt_count += 1
                campaign.last_error = None

            db.commit()
            db.refresh(campaign)

            is_premium_slot = index == PREMIUM_SLOT_INDEX
            school_class = None if is_premium_slot else _class_for_slot(day, index)

            if is_premium_slot:
                focus = "PREMIUM"
                public_class = "Premium"
                instructions = (
                    "Publication quotidienne de découverte des abonnements GANSEKOU Premium. "
                    "Présente uniquement les formules et tarifs réellement présents dans "
                    "les données. Explique sobrement l'intérêt de Premium pour les élèves, "
                    "sans promesse de réussite, fausse réduction ou urgence artificielle. "
                    "Invite à consulter les formules via le lien ajouté automatiquement. "
                    "Texte court, varié, adapté aux élèves du Cameroun, sans image."
                )
            else:
                focus = "NOUVEAUTES"
                public_class = school_class.replace("A4", "A")
                instructions = (
                    f"Publication Telegram destinée précisément aux élèves de {public_class} "
                    "au Cameroun. Si le catalogue contient des ressources explicitement "
                    f"rattachées à {public_class}, privilégie une publication sur une seule "
                    "ressource réellement présente. Si le catalogue est vide pour cette "
                    "classe, crée une question pédagogique originale avec sa correction, "
                    "sans prétendre qu'elle provient du catalogue GANSEKOU. Ne cite aucun "
                    "contenu absent des données transmises. Ne promets jamais la réussite "
                    "et ne fabrique ni prix ni disponibilité. Publication variée, engageante "
                    "et concise, sans image."
                )

            try:
                generated = await marketing_campaign_content.generate(
                    db, focus=focus, language="fr", instructions=instructions,
                    school_class=school_class,
                )
                campaign.content = generated
                campaign.content_hash = content_hash(generated)
                campaign.status = "SCHEDULED"
                campaign.scheduled_at = _scheduled_at_for_slot(
                    db, day, slot_local, now, marker,
                )
                campaign.claimed_at = None
                campaign.last_error = None
                db.commit()
                created += 1
                logger.info(
                    "[GANSEKOU MARKETING] Créneau %s généré pour %s",
                    marker, public_class,
                )
            except Exception as exc:
                db.rollback()
                failed = (
                    db.query(MarketingCampaign)
                    .filter(MarketingCampaign.title == marker)
                    .with_for_update()
                    .first()
                )
                if failed:
                    failed.status = "FAILED"
                    failed.last_error = (
                        "Génération automatique impossible: "
                        f"{type(exc).__name__}"
                    )[:1000]
                    failed.claimed_at = now
                    db.commit()
                logger.exception(
                    "[GANSEKOU MARKETING] Échec génération %s", marker,
                )

    return created
