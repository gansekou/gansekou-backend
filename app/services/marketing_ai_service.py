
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

PROFIL DU PROSPECT ET NIVEAU DES RESSOURCES :

- ecosysteme décrit la structure éducative de GANSEKOU, les règles
  d'accès et le nombre de ressources disponibles pour sa classe.
  Une classe ou une matière qui y figure n'implique pas qu'une
  ressource existe : seules catalog et les nombres le prouvent.
- catalog est limité à 10 fiches : ne dis pas qu'il n'existe rien
  d'autre si les nombres indiquent davantage.
- Ne répète pas la même liste ni la même formule d'un message à
  l'autre ; apporte seulement ce qui est nouveau.

- Le champ prospect contient ce que le prospect a déjà dit ou ce qui
  s'en déduit (Bac C = Terminale C). Ces informations sont acquises :
  ne les redemande jamais.
- Pose une question seulement si une information absente de prospect
  change réellement la ressource à proposer. Une seule à la fois.
- level_match = CONFIRME : ressource rattachée à sa classe.
- level_match = NIVEAU_NON_RENSEIGNE : ne la présente jamais comme
  adaptée à sa classe ; précise que son niveau reste à confirmer.
- Ne propose jamais un contenu d'une classe inférieure pour préparer
  un examen.
- Si catalog ne contient rien qui réponde à la demande (matière, thème
  ou type précis), dis-le honnêtement et demande : « Souhaitez-vous
  que je vous mette en relation avec un conseiller pour vérifier ? »

Les informations du catalogue et des abonnements transmises
sont les seules données vérifiées sur GANSEKOU.
"""

    CAMPAIGN_PROMPT = """
Tu es GANSEKOU AI Marketing. Tu rédiges UNE publication publicitaire pour
le canal Telegram officiel de GANSEKOU, plateforme éducative au Cameroun.
Tu n'es pas un professeur : n'enseigne rien.

RÈGLES :
- Utilise uniquement les données vérifiées transmises.
- N'invente aucun titre, prix, réduction, promotion, disponibilité,
  caractéristique ou avantage.
- N'écris un prix que s'il figure dans les données, sous la forme
  « 1500 FCFA ».
- Ne promets aucun résultat scolaire ni aucune réussite.
- N'écris aucun lien ni adresse web : ils sont ajoutés automatiquement.
- Texte simple, sans Markdown, moins de 900 caractères.
- Ton commercial professionnel, adapté au public camerounais.
- Termine par un appel à l'action qui renvoie au lien placé dessous.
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
        prospect_context: dict | None = None,
        knowledge: dict | None = None,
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
            "prospect": prospect_context or {},
            "ecosysteme": knowledge or {},
            "catalog": safe_catalog,
            # Seuls les champs commerciaux, pas les objets SQLAlchemy.
            "subscription_plans": [
                plan if isinstance(plan, dict) else {
                    "name": plan.name,
                    "price_xaf": plan.price_xaf,
                    "duration_days": plan.duration_days,
                    "period": plan.period,
                    "description": plan.description,
                }
                for plan in subscription_plans or []
            ],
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

        return await self._complete(messages, max_tokens=450)

    async def generate_campaign(
        self,
        data: dict,
        language: str = "fr",
        instructions: str | None = None,
    ) -> str:
        """Texte d'une publication pour le canal, à partir de données réelles."""

        if not self.is_configured():
            raise HTTPException(
                status_code=503,
                detail=(
                    "L'intelligence artificielle Marketing "
                    "n'est pas configurée."
                ),
            )

        request = (
            "Rédige la publication en "
            f"{'anglais' if language == 'en' else 'français'}."
        )

        if instructions:
            request += f"\nAngle souhaité par l'administrateur : {instructions}"

        return await self._complete(
            [
                {"role": "system", "content": self.CAMPAIGN_PROMPT},
                {
                    "role": "system",
                    "content": f"DONNÉES GANSEKOU VÉRIFIÉES :\n{data}",
                },
                {"role": "user", "content": request},
            ],
            max_tokens=500,
        )


    async def adapt_campaign(
        self,
        source_content: str,
        channel: str,
        language: str = "fr",
        cta_url: str = "https://app.gansekou.com",
    ) -> str:
        """Adapt verified source copy to a platform without adding claims."""
        limits = {
            "FACEBOOK": 8000,
            "INSTAGRAM": 2200,
            "TELEGRAM": 4096,
            "WHATSAPP": 1024,
        }
        if channel not in limits:
            raise HTTPException(status_code=422, detail="Canal marketing inconnu.")
        if not self.is_configured():
            raise HTTPException(
                status_code=503,
                detail="L'intelligence artificielle Marketing n'est pas configurée.",
            )
        platform_rules = {
            "FACEBOOK": "Post Facebook : accroche claire, paragraphes aérés, appel à l'action et URL cliquable. Texte brut uniquement, sans Markdown ni syntaxe de lien Markdown.",
            "INSTAGRAM": "Légende Instagram : accroche courte, ton visuel, paragraphes courts et hashtags pertinents. Texte brut uniquement, sans Markdown ni syntaxe de lien Markdown. Ne prétends pas qu'un lien est cliquable dans la légende.",
            "TELEGRAM": "Message Telegram : texte simple, emojis sobres, appel à l'action et URL.",
            "WHATSAPP": "Modèle WhatsApp : message direct, personnalisé et concis, sans Markdown ni liste longue.",
        }
        prompt = (
            f"Adapte le texte source pour {channel}. "
            f"Réponds en {'anglais' if language == 'en' else 'français'}. "
            f"{platform_rules[channel]} "
            f"Limite stricte : {limits[channel]} caractères. "
            "Retire les liens de bot Telegram (t.me) pour les réseaux non Telegram. "
            "Conserve les faits, noms, prix, avantages et conditions exactement "
            "comme dans le texte source. N'ajoute aucune affirmation, réduction, "
            "garantie, disponibilité ou donnée qui n'y figure pas. "
            "N'invente aucun hashtag de marque ou témoignage. "
            f"Intègre ce lien de destination si pertinent : {cta_url}. "
            "Retourne uniquement le texte final, sans commentaire."
        )
        return await self._complete(
            [
                {
                    "role": "system",
                    "content": (
                        "Tu es le rédacteur multicanal de GANSEKOU. "
                        "Le texte source est la seule source de vérité. "
                        "Ton travail est une adaptation éditoriale, pas "
                        "l'invention d'une nouvelle offre."
                    ),
                },
                {"role": "user", "content": prompt + "\n\nTEXTE SOURCE :\n" + source_content},
            ],
            max_tokens=700,
        )

    async def _complete(self, messages: list[dict], max_tokens: int) -> str:
        # Appel au fournisseur IA
        try:
            response = await self.client.chat.completions.create(
                model=settings.MARKETING_AI_MODEL,
                messages=messages,
                temperature=0.3,
                max_tokens=max_tokens,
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
