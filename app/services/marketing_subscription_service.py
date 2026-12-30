
from sqlalchemy.orm import Session

from app.models.subscription_plan import SubscriptionPlan


class MarketingSubscriptionService:
    """
    Consultation des offres Premium existantes de GANSEKOU.

    Le service lit uniquement les plans actifs et Premium.
    Il ne crée, ne modifie et n'active aucun abonnement.
    """

    @staticmethod
    def _serialize_plan(plan: SubscriptionPlan) -> dict:
        return {
            "id": str(plan.id),
            "code": plan.code,
            "name": plan.name,
            "price_xaf": plan.price_xaf,
            "duration_days": plan.duration_days,
            "period": plan.period,
            "description": plan.description,
            "is_premium": plan.is_premium,
            "chariow_product_id": plan.chariow_product_id,
            "purchase_available": bool(plan.chariow_product_id),
        }

    @staticmethod
    def list_active_plans(
        db: Session,
        period: str | None = None,
    ) -> list[dict]:
        """
        Retourne les formules Premium actives.

        period accepte :
        - month
        - year
        - None pour toutes les formules.
        """

        query = db.query(SubscriptionPlan).filter(
            SubscriptionPlan.is_active.is_(True),
            SubscriptionPlan.is_premium.is_(True),
        )

        if period:
            normalized_period = period.strip().lower()

            if normalized_period not in {"month", "year"}:
                return []

            query = query.filter(
                SubscriptionPlan.period == normalized_period
            )

        plans = (
            query
            .order_by(
                SubscriptionPlan.price_xaf.asc(),
                SubscriptionPlan.duration_days.asc(),
            )
            .all()
        )

        return [
            MarketingSubscriptionService._serialize_plan(plan)
            for plan in plans
        ]

    @staticmethod
    def get_plan_by_code(
        db: Session,
        code: str,
    ) -> dict | None:
        """
        Recherche une formule Premium active par son code.
        """

        if not code or not code.strip():
            return None

        plan = (
            db.query(SubscriptionPlan)
            .filter(
                SubscriptionPlan.code == code.strip(),
                SubscriptionPlan.is_active.is_(True),
                SubscriptionPlan.is_premium.is_(True),
            )
            .first()
        )

        if plan is None:
            return None

        return MarketingSubscriptionService._serialize_plan(plan)

    @staticmethod
    def build_offers_message(
        db: Session,
        language: str = "fr",
    ) -> str:
        """
        Prépare une présentation commerciale à partir
        des formules réellement enregistrées en base.
        """

        plans = MarketingSubscriptionService.list_active_plans(db)

        english = language.lower().startswith("en")

        if not plans:
            if english:
                return (
                    "GANSEKOU Premium offers are temporarily "
                    "unavailable. Please contact our team for details."
                )

            return (
                "Les formules GANSEKOU Premium ne sont actuellement "
                "pas disponibles. Contactez notre équipe pour obtenir "
                "plus d'informations."
            )

        if english:
            lines = [
                "🌟 GANSEKOU PREMIUM",
                "",
                "Discover the available subscription plans:",
                "",
            ]
        else:
            lines = [
                "🌟 GANSEKOU PREMIUM",
                "",
                "Découvrez nos formules d'abonnement disponibles :",
                "",
            ]

        for plan in plans:
            lines.append(f"**{plan['name']}**")
            lines.append(
                f"💰 {plan['price_xaf']:,} FCFA".replace(",", " ")
            )

            if english:
                lines.append(
                    f"Duration: {plan['duration_days']} days"
                )
            else:
                lines.append(
                    f"Durée : {plan['duration_days']} jours"
                )

            if plan.get("description"):
                lines.append(plan["description"])

            if not plan["purchase_available"]:
                if english:
                    lines.append(
                        "Purchase link: contact our team."
                    )
                else:
                    lines.append(
                        "Souscription : contactez notre équipe."
                    )

            lines.append("")

        if english:
            lines.append(
                "Would you like help choosing a subscription plan?"
            )
        else:
            lines.append(
                "Souhaitez-vous de l'aide pour choisir votre formule ?"
            )

        return "\n".join(lines)


marketing_subscription_service = MarketingSubscriptionService()
