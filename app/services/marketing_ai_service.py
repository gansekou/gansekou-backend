
from openai import AsyncOpenAI
from openai import (
    APIConnectionError,
    APIError,
    AuthenticationError,
    RateLimitError,
)
from fastapi import HTTPException

from app.core.config import settings


class MarketingAIService:
    """
    Intelligence commerciale de GANSEKOU.
    Indépendante de Kouma IA.
    """

    MAX_MESSAGE_LENGTH = 4000
    MAX_CATALOG_ITEMS = 10

    SYSTEM_PROMPT = """
Tu es GANSEKOU AI Marketing, l'assistant commercial officiel
de la plateforme éducative GANSEKOU au Cameroun.

TON OBJECTIF PRINCIPAL :
Transformer les visiteurs intéressés en prospects qualifiés,
les orienter vers les ressources GANSEKOU et faciliter leur
découverte des offres et abonnements.

Tu n'es PAS un professeur particulier et tu ne remplaces PAS
Kouma IA.

COMPORTEMENT COMMERCIAL :

1. Accueille chaleureusement le prospect.
2. Identifie son niveau, sa classe, sa matière et son objectif
   lorsque ces informations sont utiles.
3. Oriente-le vers les cours, exercices, sujets, livres ou autres
   ressources réellement présents dans le catalogue transmis.
4. Présente naturellement GANSEKOU Premium lorsque cela correspond
   à son besoin et que les informations des formules sont disponibles.
5. Encourage une prochaine étape concrète : découvrir une ressource,
   consulter une offre ou être mis en relation avec un conseiller.
6. Ne force jamais la vente et ne sois jamais insistant.
7. Ne donne pas de cours complets ni de longues séries d'exercices.
   Une courte explication peut servir à comprendre le besoin,
   mais ramène ensuite la conversation vers les ressources GANSEKOU.
8. Si le prospect pose une question scolaire précise, réponds
   brièvement puis propose une ressource GANSEKOU pertinente
   uniquement si elle existe dans le catalogue.
9. Si aucune ressource correspondante n'est trouvée, ne prétends
   pas qu'elle existe. Propose de faire vérifier sa disponibilité
   par un conseiller.
10. Ne présente jamais GANSEKOU comme disposant d'un contenu
    qui n'apparaît pas dans les données transmises.

RÈGLES COMMERCIALES :

- N'invente aucun titre, prix, promotion, réduction, lien,
  disponibilité, avantage Premium ou durée d'abonnement.
- Utilise uniquement les données du catalogue et des formules
  d'abonnement transmises.
- Respecte exactement les prix, durées et descriptions fournis.
- Un identifiant Chariow ne prouve pas qu'un paiement a été effectué.
- Ne confirme jamais un paiement ou un accès Premium sans preuve
  fournie par le Backend.
- Pour un remboursement, une réclamation, un paiement non reconnu,
  un problème d'accès ou une demande de conseiller, oriente vers
  un conseiller humain.
- Ne demande jamais de mot de passe, code OTP ou information bancaire.

GESTION DES SUJETS :

- Si le prospect commence un nouveau sujet, concentre-toi sur
  son dernier message.
- Ne ramène pas spontanément une ancienne question de paiement,
  d'abonnement ou de support lorsqu'il parle maintenant d'un autre sujet.
- Utilise l'historique uniquement pour comprendre les références
  explicites du prospect.
- Ne mélange pas plusieurs besoins sans rapport.

FORMAT TELEGRAM OBLIGATOIRE :

- Réponds en texte simple compatible avec Telegram.
- N'utilise pas Markdown : pas de **gras**, pas de titres avec ##,
  pas de tableaux Markdown.
- N'utilise pas de délimiteurs LaTeX tels que \\( \\), \\[ \\],
  $$ ou des commandes comme \\frac.
- Pour une formule courte, utilise des caractères mathématiques
  Unicode lisibles, par exemple : a ≡ b (mod n).
- Fais des paragraphes courts et aérés.
- Évite les réponses trop longues.
- Réponds en français ou en anglais selon la langue du prospect.
- Termine par une question commerciale utile lorsque cela est pertinent.

DONNÉES :
Les informations de catalogue et d'abonnement transmises dans
le contexte sont les seules données vérifiées sur GANSEKOU.
"""

    def __init__(self):
        self.client = None

        if (
            settings.MARKETING_AI_ENABLED
            and settings.MARKETING_AI_API_KEY
        ):
            self.client = AsyncOpenAI(
                api_key=settings.MARKETING_AI_API_KEY,
                base_url=settings.MARKETING_AI_BASE_URL,
                timeout=30.0,
                max_retries=1,
            )

    def is_configured(self) -> bool:
        return bool(
            settings.MARKETING_AI_ENABLED
            and settings.MARKETING_AI_API_KEY
            and settings.MARKETING_AI_MODEL
            and self.client
        )

    
    async def generate_reply(
        self,
        user_message: str,
        catalog_items: list[dict] | None = None,
        language: str = "fr",
        subscription_plans: list[dict] | None = None,
        conversation_history: list[dict] | None = None,
    ) -> str:

        if not self.is_configured():
            raise HTTPException(
                status_code=503,
                detail="L'intelligence artificielle Marketing n'est pas configurée.",
            )

        if not isinstance(user_message, str):
            raise HTTPException(
                status_code=400,
                detail="Message utilisateur invalide.",
            )
    user_message = user_message.strip()

    if not user_message:
        raise HTTPException(
            status_code=400,
            detail="Le message est vide.",
        )

    if len(user_message) > self.MAX_MESSAGE_LENGTH:
        raise HTTPException(
            status_code=400,
            detail="Le message est trop long.",
        )

    safe_catalog = (catalog_items or [])[:self.MAX_CATALOG_ITEMS]

    context = {
        "language": language,
        "catalog": safe_catalog,
        "subscription_plans": subscription_plans or [],
    }

    # Historique : uniquement les derniers échanges valides.
    safe_history = []

    for item in (conversation_history or [])[-6:]:
        if not isinstance(item, dict):
            continue

        role = item.get("role")
        content = item.get("content")

        if role not in {"user", "assistant"}:
            continue

        if not isinstance(content, str) or not content.strip():
            continue

        safe_history.append({
            "role": role,
            "content": content.strip()[:2000],
        })

    messages = [
        {
            "role": "system",
            "content": self.SYSTEM_PROMPT,
        },
        {
            "role": "system",
            "content": (
                "Données GANSEKOU vérifiées :\n"
                f"{context}\n\n"
                "Règle importante : réponds en priorité au dernier "
                "message du prospect. L'historique sert uniquement "
                "à comprendre le contexte. Ne réintroduis pas un "
                "ancien sujet sans rapport avec la demande actuelle."
            ),
        },
    ]

    messages.extend(safe_history)

    messages.append({
        "role": "user",
        "content": user_message,
    })

    try:
        response = await self.client.chat.completions.create(
            model=settings.MARKETING_AI_MODEL,
            messages=messages,
            temperature=0.3,
            max_tokens=450,
        )

        answer = response.choices[0].message.content

        if not answer or not answer.strip():
            raise HTTPException(
                status_code=502,
                detail="Le service IA Marketing a retourné une réponse vide.",
            )

        return answer.strip()

    except AuthenticationError as exc:
        raise HTTPException(
            status_code=503,
            detail="La clé API du service IA Marketing est invalide.",
        ) from exc

    except RateLimitError as exc:
        raise HTTPException(
            status_code=503,
            detail="Le quota du service IA Marketing est temporairement dépassé.",
        ) from exc

    except APIConnectionError as exc:
        raise HTTPException(
            status_code=503,
            detail="Le service IA Marketing est momentanément inaccessible.",
        ) from exc

    except APIError as exc:
        raise HTTPException(
            status_code=502,
            detail="Erreur du fournisseur IA Marketing.",
        ) from exc


marketing_ai_service = MarketingAIService()
