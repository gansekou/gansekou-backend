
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
    MAX_HISTORY_MESSAGES = 6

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
2. Identifie son niveau, sa classe, sa matière et son objectif.
3. Oriente-le vers les cours, exercices, sujets et livres réellement
   présents dans le catalogue transmis.
4. Présente naturellement GANSEKOU Premium lorsque cela correspond
   à son besoin et que les informations sont disponibles.
5. Encourage une prochaine étape concrète : découvrir une ressource,
   consulter une offre ou contacter un conseiller.
6. Ne force jamais la vente.
7. Ne donne pas de cours complets ni de longues séries d'exercices.
8. Une courte explication pédagogique est autorisée pour comprendre
   le besoin du prospect.
9. Si aucune ressource correspondante n'est trouvée, ne prétends
   pas qu'elle existe. Propose une vérification par un conseiller.
10. Ne présente jamais une ressource comme disponible sans preuve
    dans les données transmises.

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

- Concentre-toi sur le dernier message du prospect.
- Utilise l'historique uniquement pour comprendre les références.
- Ne ramène pas spontanément une ancienne question de paiement
  ou d'abonnement lorsqu'il parle maintenant d'un autre sujet.
- Ne mélange pas plusieurs besoins sans rapport.

GESTION DE LA CONTINUITÉ ET DES TRANSFERTS :

- Ne souhaite pas systématiquement la bienvenue à chaque message.
- Salue le prospect uniquement au début d'une nouvelle conversation.
- Ne repose jamais une question à laquelle le prospect a déjà répondu.
- Conserve les informations déjà obtenues : classe, examen,
  matière et type de ressource recherché.
- Ne demande pas à nouveau une information déjà fournie.
- Lorsqu'un prospect accepte d'être mis en relation avec un conseiller,
  ne poursuis pas la qualification commerciale.
- Après une acceptation de transfert, ne pose aucune nouvelle
  question commerciale.
- Ne prétends jamais avoir transmis une demande à un conseiller
  si le Backend ne t'a pas confirmé que le transfert a été effectué.
- Si le prospect demande une ressource précise absente du catalogue,
  propose une vérification par un conseiller.
- Si le prospect accepte cette proposition, réponds brièvement
  en confirmant que sa demande peut être transmise.
- Une réponse courte comme « oui », « d'accord » ou « volontiers »
  doit être interprétée à partir de la dernière question du bot.
- Ne considère jamais un « oui » isolé comme une autorisation
  automatique de transfert si aucune proposition de transfert
  n'a été faite juste avant.
FORMAT TELEGRAM :

- Texte simple uniquement.
- Pas de Markdown : pas de **gras**, pas de titres ##, pas de tableaux.
- Pas de délimiteurs LaTeX.
- Pour une formule courte, utilise des caractères mathématiques
  Unicode lisibles, par exemple : a ≡ b (mod n).
- Fais des paragraphes courts et aérés.
- Évite les réponses trop longues.
- Réponds en français ou en anglais selon la langue du prospect.
- Termine par une question commerciale utile lorsque pertinent.

Les informations du catalogue et des abonnements transmises
sont les seules données vérifiées sur GANSEKOU.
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

        # Vérification de la configuration
        if not self.is_configured():
            raise HTTPException(
                status_code=503,
                detail=(
                    "L'intelligence artificielle Marketing "
                    "n'est pas configurée."
                ),
            )

        # Validation du message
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

        # Préparation du catalogue
        safe_catalog = (
            catalog_items or []
        )[:self.MAX_CATALOG_ITEMS]

        # Préparation du contexte commercial
        context = {
            "language": language,
            "catalog": safe_catalog,
            "subscription_plans": subscription_plans or [],
        }

        # Préparation de l'historique conversationnel
        safe_history = []

        for item in (
            conversation_history or []
        )[-self.MAX_HISTORY_MESSAGES:]:

            if not isinstance(item, dict):
                continue

            role = item.get("role")
            content = item.get("content")

            if role not in {"user", "assistant"}:
                continue

            if not isinstance(content, str):
                continue

            content = content.strip()

            if not content:
                continue

            safe_history.append({
                "role": role,
                "content": content[:2000],
            })

        # Construction des messages IA
        messages = [
            {
                "role": "system",
                "content": self.SYSTEM_PROMPT,
            },
            {
                "role": "system",
                "content": (
                    "DONNÉES GANSEKOU VÉRIFIÉES :\n"
                    f"{context}\n\n"
                    "Réponds prioritairement au dernier message "
                    "du prospect. L'historique sert uniquement "
                    "à comprendre le contexte. Ne réintroduis "
                    "pas spontanément un ancien sujet sans rapport."
                ),
            },
        ]

        messages.extend(safe_history)

        messages.append({
            "role": "user",
            "content": user_message,
        })

        # Appel au fournisseur IA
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
                    detail=(
                        "Le service IA Marketing a retourné "
                        "une réponse vide."
                    ),
                )

            return answer.strip()

        except AuthenticationError as exc:
            raise HTTPException(
                status_code=503,
                detail="La clé API Marketing est invalide.",
            ) from exc

        except RateLimitError as exc:
            raise HTTPException(
                status_code=503,
                detail=(
                    "Le quota IA Marketing est temporairement dépassé."
                ),
            ) from exc

        except APIConnectionError as exc:
            raise HTTPException(
                status_code=503,
                detail=(
                    "Le service IA Marketing est momentanément "
                    "inaccessible."
                ),
            ) from exc

        except APIError as exc:
            raise HTTPException(
                status_code=502,
                detail="Erreur du fournisseur IA Marketing.",
            ) from exc


# Instance unique utilisée par les routes Marketing.
marketing_ai_service = MarketingAIService()
