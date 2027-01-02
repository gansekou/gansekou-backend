
import re
from uuid import UUID

from sqlalchemy import or_
from sqlalchemy.orm import Session, joinedload, selectinload

from app.models.content import Content
from app.models.content_translation import ContentTranslation
from app.models.level import Level
from app.models.subject import Subject
from app.services.marketing_context_service import (
    ProspectContext,
    SUBJECT_ALIASES,
    normalize,
    parse_school_class,
)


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
            "thumbnail_url": content.thumbnail_url,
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
    def subject_names(db: Session) -> tuple[str, ...]:
        return tuple(sorted({row[0] for row in db.query(Subject.name_fr)}))

    @staticmethod
    def _level_match(content: Content, context: ProspectContext) -> str | None:
        """
        CONFIRME : le catalogue rattache le contenu à la classe visée.
        NIVEAU_NON_RENSEIGNE : rien n'indique sa classe.
        None : le contenu vise une autre classe ou une autre série.
        """

        def fits(level, series) -> bool:
            return level == context.level and not (
                series and context.series and series != context.series
            )

        # « AUCUN » n'est pas une classe : il est ignoré par le parseur.
        classes = [
            (level, series)
            for _, level, series in (
                parse_school_class(item.name_fr) for item in content.levels
            )
            if level
        ]

        if classes:
            if any(fits(*item) for item in classes):
                return "CONFIRME"
            return None


        specialties = set()

        for item in content.specialties:
            specialty_name = (
                item.name_fr or ""
            ).strip().upper()

            if specialty_name in {"C", "D", "TI"}:
                specialties.add(specialty_name)

            elif specialty_name in {"A4 ALL", "A4 ESP"}:
                specialties.add("A4")


        if context.series and specialties and context.series not in specialties:
            return None

        # Sans classe enregistrée, un titre « Maths 6e » reste un indice.
        for translation in content.translations:
            _, level, series = parse_school_class(translation.title)
            if level and not fits(level, series):
                return None

        return "NIVEAU_NON_RENSEIGNE"

    @staticmethod
    def _matching_contents(db: Session, context: ProspectContext) -> list:
        """
        Couples (contenu, correspondance) des matières et de la classe du
        prospect, ressources confirmées en premier.
        """

        query = MarketingCatalogService._base_query(db).options(
            selectinload(Content.levels).joinedload(Level.cycle),
            selectinload(Content.specialties),
        )

        if context.subjects:
            wanted = [
                normalize(SUBJECT_ALIASES.get(name, name))
                for name in context.subjects
            ]
            subject_ids = [
                subject.id
                for subject in db.query(Subject)
                if any(
                    re.fullmatch(pattern, normalize(subject.name_fr))
                    for pattern in wanted
                )
            ]
            query = query.filter(Content.subject_id.in_(subject_ids))

        # ponytail: filtrage en mémoire ; passer en SQL si le catalogue
        # dépasse quelques milliers de contenus.
        contents = query.order_by(
            Content.published_at.desc().nullslast(),
            Content.created_at.desc(),
        ).all()

        matches = []

        for content in contents:
            match = (
                MarketingCatalogService._level_match(content, context)
                if context.level
                else "NIVEAU_NON_DEMANDE"
            )

            if match:
                matches.append((content, match))

        # Confirmés d'abord, puis le type et le format demandés.
        matches.sort(
            key=lambda pair: (
                pair[1] != "CONFIRME",
                bool(context.needs)
                and pair[0].content_type not in context.needs,
                bool(context.formats)
                and pair[0].content_format not in context.formats,
            )
        )

        return matches

    
    @staticmethod
    def list_for_school_class(
        db: Session,
        school_class: str,
        language: str = "fr",
        limit: int = 5,
    ) -> list[dict]:

        _, level, series = parse_school_class(school_class)

        if not level:
            return []

        context = ProspectContext(
            level=level,
            series=series,
        )

        matches = MarketingCatalogService._matching_contents(
            db,
            context,
        )

        confirmed = [
            item
            for item, match in matches
            if match == "CONFIRME"
        ]

        return [
            {
                **MarketingCatalogService._serialize_content(
                    item,
                    language,
                ),
                "levels": [
                    level.name_fr
                    for level in item.levels
                ],
                "specialties": [
                    specialty.name_fr
                    for specialty in item.specialties
                ],
            }
            for item in confirmed[:max(1, min(limit, 20))]
        ]


    @staticmethod
    def availability(
        db: Session,
        context: ProspectContext,
        language: str = "fr",
    ) -> dict:
        """
        Nombre de ressources par matière et par type pour la classe du
        prospect, toutes matières confondues.
        """

        whole_class = ProspectContext(
            level=context.level, series=context.series
        )
        result: dict = {"CONFIRME": {}, "NIVEAU_NON_RENSEIGNE": {}}

        for content, match in MarketingCatalogService._matching_contents(
            db, whole_class
        ):
            if not content.subject:
                continue

            name = (
                content.subject.name_en
                if language == "en"
                else content.subject.name_fr
            )
            counts = result[match].setdefault(name, {})
            counts[content.content_type] = (
                counts.get(content.content_type, 0) + 1
            )

        return result

    @staticmethod
    def search_for_prospect(
        db: Session,
        context: ProspectContext,
        message: str,
        language: str = "fr",
        limit: int = 10,
    ) -> list[dict]:
        """
        Recherche guidée par tout ce que le prospect a déjà dit.
        Sans classe ni matière connue : recherche textuelle habituelle.
        """

        if not context.level and not context.subjects:
            return MarketingCatalogService.search_catalog(
                db=db,
                search_term=message,
                language=language,
                limit=limit,
            )

        matches = MarketingCatalogService._matching_contents(db, context)

        return [
            {
                **MarketingCatalogService._serialize_content(item, language),
                "levels": [level.name_fr for level in item.levels],
                "cycles": sorted({
                    level.cycle.name_fr
                    for level in item.levels
                    if level.cycle and level.cycle.name_fr != "AUCUN"
                }),
                "specialties": [
                    specialty.name_fr for specialty in item.specialties
                ],
                "available_offline": bool(item.is_available_offline),
                "related": [
                    {
                        "relation": relation.relation_type,
                        "title": MarketingCatalogService._serialize_content(
                            relation.child_content, language
                        )["title"],
                    }
                    for relation in item.child_relations
                    if relation.child_content.status == "APPROVED"
                    and relation.child_content.content_type
                    in PUBLIC_CONTENT_TYPES
                    and (
                        not context.level
                        or MarketingCatalogService._level_match(
                            relation.child_content, context
                        )
                    )
                ],
                "level_match": match,
            }
            for item, match in matches[:limit]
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
