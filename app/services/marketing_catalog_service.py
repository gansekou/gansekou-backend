
from uuid import UUID

from sqlalchemy import or_
from sqlalchemy.orm import Session, joinedload, selectinload

from app.models.content import Content
from app.models.content_translation import ContentTranslation


# Ces types correspondent aux types exposés par le catalogue public
# dans app/api/routes/contents.py.
PUBLIC_CONTENT_TYPES = {
    "COURS",
    "EXERCICE",
    "SUJET",
    "LIVRE",
}


class MarketingCatalogService:
    """
    Service de consultation du catalogue GANSEKOU pour le module Marketing.

    Il lit directement les modèles existants du Backend.
    Il ne crée aucun produit et ne modifie aucune donnée.
    """

    @staticmethod
    def _select_translation(
        translations: list[ContentTranslation],
        language: str = "fr",
    ) -> ContentTranslation | None:
        """
        Sélectionne la traduction correspondant à la langue demandée.

        Ordre de priorité :
        1. langue demandée ;
        2. français ;
        3. anglais ;
        4. première traduction disponible.
        """

        if not translations:
            return None

        requested_language = (language or "fr").lower()[:2]

        for translation in translations:
            if (translation.language or "").lower() == requested_language:
                return translation

        for translation in translations:
            if (translation.language or "").lower() == "fr":
                return translation

        for translation in translations:
            if (translation.language or "").lower() == "en":
                return translation

        return translations[0]

    @staticmethod
    def _serialize_content(
        content: Content,
        language: str = "fr",
    ) -> dict:
        """
        Transforme un contenu GANSEKOU en informations commerciales
        utilisables par le futur assistant Telegram.
        """

        translation = MarketingCatalogService._select_translation(
            content.translations,
            language,
        )

        subject = content.subject

        if subject:
            subject_name = (
                subject.name_en
                if language.lower().startswith("en")
                else subject.name_fr
            )
        else:
            subject_name = None

        return {
            "id": str(content.id),
            "title": (
                translation.title
                if translation
                else "Titre non disponible"
            ),
            "description": (
                translation.short_description
                or translation.description
                if translation
                else None
            ),
            "content_type": content.content_type,
            "content_format": content.content_format,
            "subject": subject_name,
            "price_xaf": content.price_xaf,
            "is_premium": content.is_premium,
            "chariow_available": bool(
                content.chariow_product_id
            ),
            "estimated_duration_minutes": (
                content.estimated_duration_minutes
            ),
            "difficulty_level": content.difficulty_level,
            "tags": content.tags,
            "published_at": (
                content.published_at.isoformat()
                if content.published_at
                else None
            ),
        }

    @staticmethod
    def _base_query(db: Session):
        """
        Construit la requête de base du catalogue public.
        """

        return (
            db.query(Content)
            .options(
                joinedload(Content.subject),
                selectinload(Content.translations),
            )
            .filter(
                Content.status == "APPROVED",
                Content.content_type.in_(PUBLIC_CONTENT_TYPES),
            )
        )

    @staticmethod
    def search_catalog(
        db: Session,
        search_term: str | None = None,
        content_type: str | None = None,
        language: str = "fr",
        limit: int = 10,
    ) -> list[dict]:
        """
        Recherche des contenus publiés dans le catalogue GANSEKOU.

        Paramètres :
        - db : session SQLAlchemy existante ;
        - search_term : titre, description, mot-clé ou contenu ;
        - content_type : COURS, EXERCICE, SUJET ou LIVRE ;
        - language : fr ou en ;
        - limit : nombre maximal de résultats.

        Retourne uniquement des contenus APPROVED.
        """

        safe_limit = max(1, min(limit, 50))

        query = MarketingCatalogService._base_query(db)

        if content_type:
            normalized_type = content_type.strip().upper()

            if normalized_type not in PUBLIC_CONTENT_TYPES:
                return []

            query = query.filter(
                Content.content_type == normalized_type
            )

        if search_term and search_term.strip():
            pattern = f"%{search_term.strip()}%"

            query = query.filter(
                or_(
                    Content.tags.ilike(pattern),
                    Content.content_details.ilike(pattern),
                    Content.translations.any(
                        or_(
                            ContentTranslation.title.ilike(pattern),
                            ContentTranslation.short_description.ilike(
                                pattern
                            ),
                            ContentTranslation.description.ilike(
                                pattern
                            ),
                            ContentTranslation.keywords.ilike(
                                pattern
                            ),
                        )
                    ),
                )
            )

        contents = (
            query
            .order_by(
                Content.published_at.desc().nullslast(),
                Content.created_at.desc(),
            )
            .limit(safe_limit)
            .all()
        )

        return [
            MarketingCatalogService._serialize_content(
                item,
                language,
            )
            for item in contents
        ]

    @staticmethod
    def get_content_by_id(
        db: Session,
        content_id: UUID | str,
        language: str = "fr",
    ) -> dict | None:
        """
        Récupère un contenu précis uniquement s'il est publié
        et appartient au catalogue public.
        """

        try:
            parsed_id = (
                content_id
                if isinstance(content_id, UUID)
                else UUID(str(content_id))
            )
        except (ValueError, TypeError, AttributeError):
            return None

        content = (
            MarketingCatalogService._base_query(db)
            .filter(Content.id == parsed_id)
            .first()
        )

        if content is None:
            return None

        return MarketingCatalogService._serialize_content(
            content,
            language,
        )

    @staticmethod
    def list_catalog(
        db: Session,
        language: str = "fr",
        content_type: str | None = None,
        limit: int = 20,
    ) -> list[dict]:
        """
        Liste les contenus publiés, sans recherche textuelle.
        """

        safe_limit = max(1, min(limit, 50))

        query = MarketingCatalogService._base_query(db)

        if content_type:
            normalized_type = content_type.strip().upper()

            if normalized_type not in PUBLIC_CONTENT_TYPES:
                return []

            query = query.filter(
                Content.content_type == normalized_type
            )

        contents = (
            query
            .order_by(
                Content.published_at.desc().nullslast(),
                Content.created_at.desc(),
            )
            .limit(safe_limit)
            .all()
        )

        return [
            MarketingCatalogService._serialize_content(
                item,
                language,
            )
            for item in contents
        ]


marketing_catalog_service = MarketingCatalogService()
