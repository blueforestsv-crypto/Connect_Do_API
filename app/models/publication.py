import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    SmallInteger,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.user import User
    from app.models.application import Application


class Publication(Base):
    __tablename__ = "publications"

    __table_args__ = (
        CheckConstraint(
            "type IN ('general', 'internship', 'job', 'social_service', 'freelance', 'announcement', 'challenge')",
            name="ck_publications_type",
        ),
        CheckConstraint(
            "modality IS NULL OR modality IN ('remote', 'onsite', 'hybrid')",
            name="ck_publications_modality",
        ),
        CheckConstraint(
            "visibility IN ('public', 'contacts', 'private')",
            name="ck_publications_visibility",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    author_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    type: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="general",
        index=True,
    )

    title: Mapped[str] = mapped_column(
        String(160),
        nullable=False,
    )

    description: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    location: Mapped[str | None] = mapped_column(
        String(120),
        nullable=True,
    )

    modality: Mapped[str | None] = mapped_column(
        String(30),
        nullable=True,
    )

    visibility: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="contacts",
        index=True,
    )

    image_url: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )

    media_items: Mapped[list[dict] | None] = mapped_column(
        JSONB,
        nullable=True,
        default=list,
    )

    # Personas mencionadas con @: [{"id": "...", "name": "Ana López"}].
    mentions: Mapped[list[dict] | None] = mapped_column(JSONB, nullable=True)

    # Ofertas: habilidades que piden y en cuántos días prometen responder.
    skills: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    response_days: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)

    # Retos: hasta cuándo se participa y qué se gana. Al elegir ganadores se
    # llena closed_at.
    deadline_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    prize: Mapped[str | None] = mapped_column(String(120), nullable=True)

    # Publicación de otra persona que se comparte en el inicio propio.
    shared_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("publications.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        index=True,
    )

    # Oferta cerrada por la empresa: sigue visible pero no recibe postulaciones.
    closed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    author: Mapped["User"] = relationship(
        "User",
        back_populates="publications",
    )

    applications: Mapped[list["Application"]] = relationship(
        "Application",
        back_populates="publication",
        cascade="all, delete-orphan",
    )
