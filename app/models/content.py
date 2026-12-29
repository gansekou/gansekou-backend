import uuid

from sqlalchemy import (
    String,
    Boolean,
    Integer,
    DateTime,
    ForeignKey,
    Text,
    CheckConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func
from sqlalchemy.dialects.postgresql import UUID

from app.database.base import Base
from app.models.content_relation import ContentRelation
from app.models.content_translation import ContentTranslation

from app.models.content_level import ContentLevel
from app.models.content_specialty import ContentSpecialty

class Content(Base):
    __tablename__ = "contents"
    __table_args__ = (
        CheckConstraint(
            "price_xaf >= 0",
            name="ck_contents_price_xaf_non_negative",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4
    )

    author_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id"),
        nullable=False,
        index=True
    )

    subject_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("subjects.id"),
        nullable=False,
        index=True
    )


    # COURSE / QUIZ / EXAM / PDF / VIDEO / AUDIO
    content_type: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        index=True
    )

    # Format de présentation du contenu
    # TEXT, PDF, AUDIO, VIDEO, IMAGE, EXTERNAL
    content_format: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="PDF",
        server_default="PDF",
        index=True,
    )
    
    # Contenu pédagogique en Markdown
    # Les formules mathématiques peuvent utiliser KaTeX
    content_details: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    # DRAFT / PUBLISHED / ARCHIVED
    status: Mapped[str] = mapped_column(
        String(30),
        default="PENDING",
        index=True
    )

    file_url: Mapped[str | None] = mapped_column(
        String,
        nullable=True
    )

    thumbnail_url: Mapped[str | None] = mapped_column(
        String,
        nullable=True
    )

    video_url: Mapped[str | None] = mapped_column(
        String,
        nullable=True
    )

    audio_url: Mapped[str | None] = mapped_column(
        String,
        nullable=True
    )

    external_url: Mapped[str | None] = mapped_column(
        String,
        nullable=True
    )

    estimated_duration_minutes: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True
    )

    difficulty_level: Mapped[str | None] = mapped_column(
        String(30),
        nullable=True
    )

    tags: Mapped[str | None] = mapped_column(
        Text,
        nullable=True
    )

    is_featured: Mapped[bool] = mapped_column(
        Boolean,
        default=False
    )

    is_premium: Mapped[bool] = mapped_column(
        Boolean,
        default=False
    )

    # Prix de vente des livres en FCFA.
    # Les autres types de contenus restent gratuits.
    price_xaf: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )

    # Identifiant du produit correspondant dans Chariow.
    chariow_product_id: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    is_downloadable: Mapped[bool] = mapped_column(
        Boolean,
        default=True
    )

    is_available_offline: Mapped[bool] = mapped_column(
        Boolean,
        default=False
    )

    allow_comments: Mapped[bool] = mapped_column(
        Boolean,
        default=True
    )

    allow_ai_summary: Mapped[bool] = mapped_column(
        Boolean,
        default=True
    )

    total_views: Mapped[int] = mapped_column(
        Integer,
        default=0
    )

    total_downloads: Mapped[int] = mapped_column(
        Integer,
        default=0
    )

    total_likes: Mapped[int] = mapped_column(
        Integer,
        default=0
    )

    total_shares: Mapped[int] = mapped_column(
        Integer,
        default=0
    )

    average_rating: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True
    )

    version: Mapped[int] = mapped_column(
        Integer,
        default=1
    )

    published_at: Mapped[DateTime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    created_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now()
    )

    updated_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now()
    )

    author = relationship("User")

    subject = relationship("Subject")

    levels = relationship(
        "Level",
        secondary="content_levels",
        back_populates="contents",
    )
    
    specialties = relationship(
        "Specialty",
        secondary="content_specialties",
        back_populates="contents",
    )

    translations = relationship(
        "ContentTranslation",
        back_populates="content",
        cascade="all, delete-orphan",
    )

    # ------------------------------------------------------------------
    # Relations pédagogiques entre contenus
    # ------------------------------------------------------------------

    child_relations = relationship(
        "ContentRelation",
        foreign_keys="ContentRelation.parent_content_id",
        back_populates="parent_content",
        cascade="all, delete-orphan",
    )

    parent_relations = relationship(
        "ContentRelation",
        foreign_keys="ContentRelation.child_content_id",
        back_populates="child_content",
        cascade="all, delete-orphan",
    )
