from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

from app.core.content_access import normalize_content_type
from app.schemas.common import ORMBaseSchema
from app.schemas.content_translation import ContentTranslationResponse

ContentFormat = Literal[
    "TEXT",
    "PDF",
    "AUDIO",
    "VIDEO",
    "IMAGE",
    "EXTERNAL",
]

class ContentCreate(BaseModel):
    author_id: UUID
    subject_id: UUID

    level_ids: list[UUID] = Field(
        default_factory=list
    )

    specialty_ids: list[UUID] = Field(
        default_factory=list
    )

    content_type: str

    content_format: ContentFormat = "PDF"

    content_details: str | None = None

    related_content_ids: list[UUID] = Field(
        default_factory=list
    )

    file_url: str | None = None
    thumbnail_url: str | None = None

    status: str = "PENDING"
    is_premium: bool = False

    price_xaf: int = Field(
        default=0,
        ge=0,
        description="Prix du livre en FCFA. 0 signifie gratuit."
    )

    chariow_product_id: str | None = Field(
        default=None,
        max_length=100,
        description="Identifiant du produit Chariow associé au livre payant.",
    )

    is_available_offline: bool = False
    version: int = 1

    @field_validator("content_type")
    @classmethod
    def validate_content_type(
        cls,
        value: str,
    ) -> str:
        return normalize_content_type(value)

@model_validator(mode="after")
def validate_book_price(self):
    if self.content_type != "LIVRE":
        if self.price_xaf != 0:
            raise ValueError(
                "Le prix ne peut être défini que pour un contenu LIVRE."
            )

        if self.chariow_product_id:
            raise ValueError(
                "Le Chariow Product ID ne peut être défini que pour un LIVRE."
            )

        return self

    product_id = (self.chariow_product_id or "").strip()

    if self.price_xaf > 0 and not product_id:
        raise ValueError(
            "Le Chariow Product ID est obligatoire pour un livre payant."
        )

    self.chariow_product_id = product_id or None

    return self


class ContentResponse(ORMBaseSchema):
    id: UUID

    author_id: UUID
    subject_id: UUID

    level_ids: list[UUID] = Field(
        default_factory=list
    )

    specialty_ids: list[UUID] = Field(
        default_factory=list
    )

    title: str | None = None

    translations: list[
        ContentTranslationResponse
    ] = Field(
        default_factory=list
    )

    content_type: str

    content_format: ContentFormat = "PDF"

    content_details: str | None = None


    file_url: str | None = None
    thumbnail_url: str | None = None

    
    status: str
    is_premium: bool
    
    # Indique si l'utilisateur courant peut lire le contenu.
    # La fiche descriptive reste accessible même si ce champ vaut False.
    has_access: bool = True

    price_xaf: int = 0

    chariow_product_id: str | None = None

    is_available_offline: bool
    version: int

    created_at: datetime
    updated_at: datetime
    total_views: int = 0
    total_downloads: int = 0
    total_likes: int = 0

    @model_validator(mode="before")
    @classmethod
    def populate_relation_ids(
        cls,
        data: Any,
    ):
        """
        Transforme les relations SQLAlchemy :

            content.levels
                -> level_ids

            content.specialties
                -> specialty_ids

        afin que l'API puisse continuer à retourner
        directement les identifiants.
        """

        # ----------------------------------------------------
        # Objet SQLAlchemy
        # ----------------------------------------------------

        if hasattr(data, "levels"):

            levels = getattr(
                data,
                "levels",
                None,
            )

            specialties = getattr(
                data,
                "specialties",
                None,
            )

            return {
                "id": data.id,
                "author_id": data.author_id,
                "subject_id": data.subject_id,

                "level_ids": [
                    level.id
                    for level in (levels or [])
                ],

                "specialty_ids": [
                    specialty.id
                    for specialty in (specialties or [])
                ],

                "title": getattr(
                    data,
                    "title",
                    None,
                ),

                "translations": getattr(
                    data,
                    "translations",
                    [],
                ),

                "content_type": data.content_type,

                "content_format": getattr(
                    data,
                    "content_format",
                    "PDF",
                ),
                
                "content_details": getattr(
                    data,
                    "content_details",
                    None,
                ),
                
                "file_url": getattr(
                    data,
                    "file_url",
                    None,
                ),

                "thumbnail_url": getattr(
                    data,
                    "thumbnail_url",
                    None,
                ),

                "status": data.status,
                "is_premium": data.is_premium,

                "price_xaf": getattr(
                    data,
                    "price_xaf",
                    0,
                ),

                "is_available_offline": (
                    data.is_available_offline
                ),

                "version": data.version,

                "created_at": data.created_at,
                "updated_at": data.updated_at,
                "total_views": getattr(data, "total_views", 0) or 0,
                "total_downloads": getattr(data, "total_downloads", 0) or 0,
                "total_likes": getattr(data, "total_likes", 0) or 0,
                
            }

        return data
