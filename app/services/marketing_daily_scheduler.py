
"""Génération quotidienne de cinq campagnes Telegram."""

import logging
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.marketing_campaign import MarketingCampaign
from app.services import marketing_campaign_content
from app.services.marketing_campaign_service import (
    allowed_destination,
    content_hash,
)

logger = logging.getLogger("uvicorn.error")

LOCAL_TZ = ZoneInfo("Africa/Douala")

SLOTS = (
    (6, 30),
    (9, 30),
    (12, 30),
    (16, 30),
    (19, 30),
)

SCHOOL_CLASSES = (
    "Terminale C",
    "Terminale D",
    "Terminale A4",
    "Première C",
    "Première D",
    "Première A4",
    "Troisième",
)

SLOT_GRACE = timedelta(minutes=60)
RESERVATION_TIMEOUT = timedelta(minutes=15)
GENERATION_RETRY_DELAY = timedelta(minutes=5)
MAX_GENERATION_ATTEMPTS = 3

LOCK_ID = 731904205


def _slot_datetime(day, hour, minute):
    return datetime.combine(
        day,
        time(hour, minute),
        tzinfo=LOCAL_TZ,
    )


def _class_for_slot(day, slot_index):
    offset = day.timetuple().tm_yday - 1

    return SCHOOL_CLASSES[
        (offset * len(SLOTS) + slot_index)
        % len(SCHOOL_CLASSES)
    ]


async def ensure_daily_campaigns(
    db: Session,
    now: datetime | None = None,
) -> int:

    if not settings.MARKETING_DAILY_AUTOPUBLISH_ENABLED:
        return 0

    now = now or datetime.now(timezone.utc)
    local_now = now.astimezone(LOCAL_TZ)

    created = 0

    for index, (hour, minute) in enumerate(SLOTS):

        slot_local = _slot_datetime(
            local_now.date(),
            hour,
            minute,
        )

        age = local_now - slot_local

        if age < timedelta(0) or age > SLOT_GRACE:
            continue

        marker = (
            f"AUTO_TG:{local_now:%Y%m%d}:"
            f"{hour:02d}{minute:02d}"
        )

        # Protection contre plusieurs workers Railway.
        locked = db.execute(
            text(
                "SELECT pg_try_advisory_xact_lock(:lock_id)"
            ),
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
            campaign
            and campaign.status == "DRAFT"
            and campaign.claimed_at
            and campaign.claimed_at
            < now - RESERVATION_TIMEOUT
        )

        retry_failed_generation = bool(
            campaign
            and campaign.status == "FAILED"
            and campaign.content is None
            and campaign.attempt_count < MAX_GENERATION_ATTEMPTS
            and campaign.claimed_at
            and campaign.claimed_at
            < now - GENERATION_RETRY_DELAY
        )

        if campaign and not (
            retry_stale_draft
            or retry_failed_generation
        ):
            db.commit()
            continue

        if campaign is None:
            campaign = MarketingCampaign(
                title=marker,
                language="fr",
                destination=allowed_destination(),
                status="DRAFT",
                claimed_at=now,
                attempt_count=1,
            )
            db.add(campaign)

        else:
            campaign.status = "DRAFT"
            campaign.claimed_at = now
            campaign.attempt_count += 1
            campaign.last_error = None

        db.commit()
        db.refresh(campaign)

        school_class = _class_for_slot(
            local_now.date(),
            index,
        )
        public_class = school_class.replace("A4", "A")

        if index == len(SLOTS) - 1:
            focus = "PREMIUM"
            target_class = None
            instructions = (
                "Publication commerciale du soir consacrée aux formules "
                "GANSEKOU Premium. Présente uniquement les formules, prix, "
                "durées et avantages réellement présents dans les données "
                "transmises. Oriente vers le parcours officiel d'abonnement "
                "GANSEKOU. N'invente aucune réduction, aucun avantage ni "
                "aucune condition."
            )
        else:
            focus = "NOUVEAUTES"
            target_class = school_class
            instructions = (
                f"Publication destinée précisément aux élèves de {public_class} "
                "au Cameroun. Utilise uniquement les ressources du catalogue "
                f"explicitement rattachées à {public_class}. "
                "Présente une seule idée pédagogique utile ou une ressource "
                "vérifiée. Ne cite aucun contenu absent des données transmises. "
                "Ne promets jamais la réussite et ne fabrique ni prix ni "
                "disponibilité. Rédige une publication variée, engageante "
                "et concise, sans inventer de visuel."
            )

        try:
            generated, media_url = await marketing_campaign_content.generate_with_media(
                db,
                focus=focus,
                language="fr",
                instructions=instructions,
                school_class=target_class,
                prefer_media=True,
            )

            campaign.content = generated
            campaign.media_url = media_url
            campaign.content_hash = content_hash(generated)
            campaign.status = "SCHEDULED"
            campaign.scheduled_at = (
                slot_local.astimezone(timezone.utc)
            )
            campaign.claimed_at = None
            campaign.last_error = None

            db.commit()

            created += 1

            logger.info(
                "[GANSEKOU MARKETING] Créneau %s généré (focus=%s)",
                marker,
                focus,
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
                "[GANSEKOU MARKETING] Échec génération %s",
                marker,
            )

    return created
