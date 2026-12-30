
from sqlalchemy.orm import Session

from app.models.subscription_plan import SubscriptionPlan


class MarketingSubscriptionService:

    SUBSCRIPTION_URL = "https://app.gansekou.com/subscription"

    @staticmethod
    def list_active_plans(
        db: Session,
        period: str | None = None,
    ) -> list[SubscriptionPlan]:

        query = db.query(SubscriptionPlan).filter(
            SubscriptionPlan.is_active.is_(True),
            SubscriptionPlan.is_premium.is_(True),
        )

        if period:
            query = query.filter(
                SubscriptionPlan.period == period
            )

        return query.order_by(
            SubscriptionPlan.price_xaf.asc(),
            SubscriptionPlan.duration_days.asc(),
        ).all()

    @staticmethod
    def build_offers_message(
        db: Session,
        language: str = "fr",
    ) -> str:

        plans = MarketingSubscriptionService.list_active_plans(db)

        if not plans:
            if language == "en":
                return (
                    "No Premium subscription is currently available. "
                    "Please contact the GANSEKOU team."
                )

            return (
                "Aucune formule Premium n'est actuellement disponible. "
                "Veuillez contacter l'équipe GANSEKOU."
            )

        if language == "en":
            lines = [
                "🌟 GANSEKOU PREMIUM SUBSCRIPTIONS",
                "",
            ]
        else:
            lines = [
                "🌟 ABONNEMENTS GANSEKOU PREMIUM",
                "",
            ]

        monthly = [p for p in plans if p.period == "month"]
        yearly = [p for p in plans if p.period == "year"]
        other = [
            p for p in plans
            if p.period not in ("month", "year")
        ]

        sections = [
            (
                monthly,
                "📅 FORMULES MENSUELLES"
                if language == "fr"
                else "📅 MONTHLY PLANS",
            ),
            (
                yearly,
                "🗓️ FORMULES ANNUELLES"
                if language == "fr"
                else "🗓️ YEARLY PLANS",
            ),
            (
                other,
                "✨ AUTRES FORMULES"
                if language == "fr"
                else "✨ OTHER PLANS",
            ),
        ]

        for section_plans, title in sections:
            if not section_plans:
                continue

            lines.append(title)

            for plan in section_plans:
                price = f"{plan.price_xaf:,}".replace(",", " ")

                lines.append("")
                lines.append(f"• {plan.name}")
                lines.append(
                    f"  💰 {price} FCFA"
                )
                lines.append(
                    f"  ⏳ {plan.duration_days} jours"
                )

                if plan.description:
                    lines.append(
                        f"  {plan.description.strip()}"
                    )

                if (
                    not plan.chariow_product_id
                    or plan.price_xaf <= 0
                    or plan.duration_days <= 0
                ):
                    lines.append(
                        "  ⚠️ Paiement en ligne momentanément indisponible."
                        if language == "fr"
                        else "  ⚠️ Online payment is currently unavailable."
                    )

        lines.append("")

        if language == "en":
            lines.extend([
                "To subscribe:",
                "1. Open your GANSEKOU account.",
                "2. Sign in.",
                "3. Choose your Premium plan.",
                "4. Continue to payment.",
                "",
                "Your subscription will be activated according "
                "to the payment confirmation received by GANSEKOU.",
            ])
        else:
            lines.extend([
                "Pour souscrire :",
                "1. Ouvrez votre compte GANSEKOU.",
                "2. Connectez-vous.",
                "3. Choisissez votre formule Premium.",
                "4. Continuez vers le paiement.",
                "",
                "Votre abonnement sera activé après confirmation "
                "du paiement par GANSEKOU.",
            ])

        return "\n".join(lines)

    @staticmethod
    def build_subscription_keyboard(
        language: str = "fr",
    ) -> dict:

        button_text = (
            "View plans and pay"
            if language == "en"
            else "Voir les formules et payer"
        )

        return {
            "inline_keyboard": [
                [
                    {
                        "text": button_text,
                        "url": MarketingSubscriptionService.SUBSCRIPTION_URL,
                    }
                ]
            ]
        }


marketing_subscription_service = MarketingSubscriptionService()
