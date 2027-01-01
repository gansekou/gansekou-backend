"""
Connaissance de l'écosystème GANSEKOU pour l'IA Marketing.

Lecture seule, à partir des services existants. Un prospect n'a pas de
compte : seules des métadonnées publiques sont exposées (structure
éducative, fiches des contenus APPROVED, formules actives). Jamais de
fichier, de texte de cours ni de donnée d'utilisateur.

Indépendant de Kouma IA.
"""

from sqlalchemy.orm import Session

from app.crud.education import education_cycle, level, specialty, subject
from app.services.marketing_catalog_service import marketing_catalog_service
from app.services.marketing_context_service import ProspectContext
from app.services.marketing_subscription_service import (
    marketing_subscription_service,
)


# Règles appliquées par require_content_access (routes/contents.py).
ACCESS_RULES = [
    "Un contenu Premium nécessite un abonnement Premium actif.",
    "Un livre payant s'achète à l'unité, avec un accès permanent ; "
    "l'abonnement Premium ne le remplace pas.",
]

# Valeurs « aucun » de la base : ce ne sont ni des classes ni des séries.
_NONE = {"AUCUN", "AUCUNE", "NONE"}


def _named(items, language):
    attribute = "name_en" if language == "en" else "name_fr"

    return [
        (item, getattr(item, attribute))
        for item in items
        if item.name_fr.upper() not in _NONE
    ]


class MarketingKnowledgeService:

    @staticmethod
    def education(db: Session, language: str = "fr") -> dict:
        levels = sorted(level.get_all(db), key=lambda item: item.order_index)
        cycles = _named(education_cycle.get_all(db), language)

        return {
            "cycles": {
                name: [
                    level_name
                    for item, level_name in _named(levels, language)
                    if item.cycle_id == cycle.id
                ]
                for cycle, name in cycles
            },
            "series_et_specialites": {
                name: (
                    item.description_en
                    if language == "en"
                    else item.description_fr
                )
                for item, name in _named(specialty.get_all(db), language)
            },
            "matieres": sorted(
                {name for _, name in _named(subject.get_all(db), language)}
            ),
        }

    @staticmethod
    def offers(db: Session) -> list[dict]:
        return [
            {
                "name": plan.name,
                "price_xaf": plan.price_xaf,
                "duration_days": plan.duration_days,
                "period": plan.period,
                "description": plan.description,
                "online_payment_available": bool(
                    plan.chariow_product_id
                    and plan.price_xaf > 0
                    and plan.duration_days > 0
                ),
            }
            for plan in marketing_subscription_service.list_active_plans(db)
        ]

    @staticmethod
    def build(
        db: Session,
        context: ProspectContext,
        language: str = "fr",
    ) -> dict:
        knowledge = {
            "structure_educative": MarketingKnowledgeService.education(
                db, language
            ),
            "regles_d_acces": ACCESS_RULES,
        }

        if context.level:
            knowledge["ressources_pour_sa_classe"] = (
                marketing_catalog_service.availability(db, context, language)
            )

        return knowledge


marketing_knowledge_service = MarketingKnowledgeService()
