"""Tests unitaires du calendrier éditorial quotidien."""

# Configure l'environnement avant les imports de l'application.
from test_marketing import LLM, Telegram, author_id  # noqa: F401

from collections import Counter
from datetime import date, datetime, timezone

from app.services import marketing_daily_scheduler as scheduler


def test_cinq_creneaux_dans_l_ordre_attendu():
    assert scheduler.SLOTS == (
        (6, 30), (9, 30), (12, 30), (16, 30), (19, 30)
    )


def test_le_dernier_creneau_est_reserve_a_premium():
    assert scheduler.PREMIUM_SLOT_INDEX == 4
    assert scheduler.PREMIUM_SLOT_INDEX == len(scheduler.SLOTS) - 1


def test_rotation_des_classes_est_equilibree_sur_sept_jours():
    counts = Counter(
        scheduler._class_for_slot(date(2027, 1, 1) + __import__("datetime").timedelta(days=day), slot)
        for day in range(7)
        for slot in range(scheduler.PREMIUM_SLOT_INDEX)
    )
    assert set(counts) == set(scheduler.SCHOOL_CLASSES)
    assert set(counts.values()) == {2, 3}


def test_creneaux_utilisent_le_fuseau_du_cameroun():
    slot = scheduler._slot_datetime(date(2027, 1, 2), 6, 30)
    assert slot.tzinfo == scheduler.LOCAL_TZ
    assert slot.hour == 6 and slot.minute == 30
    assert slot.astimezone(timezone.utc).hour == 5


def test_rotation_est_deterministe_pour_un_meme_jour():
    day = date(2027, 1, 2)
    assert [
        scheduler._class_for_slot(day, i)
        for i in range(scheduler.PREMIUM_SLOT_INDEX)
    ] == [
        scheduler._class_for_slot(day, i)
        for i in range(scheduler.PREMIUM_SLOT_INDEX)
    ]
