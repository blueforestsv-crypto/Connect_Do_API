import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.models.user import User


class Profile(Base):
    __tablename__ = "profiles"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
        index=True,
    )

    phone: Mapped[str | None] = mapped_column(
        String(30),
        nullable=True,
    )

    university: Mapped[str | None] = mapped_column(
        String(200),
        nullable=True,
    )

    academic_level: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    career: Mapped[str | None] = mapped_column(
        String(200),
        nullable=True,
    )

    academic_cycle: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    bio: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    portfolio_url: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )

    avatar_url: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )

    profile_image_base64: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    cv_url: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )

    # Solo empresas.
    company_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    company_sector: Mapped[str | None] = mapped_column(String(120), nullable=True)
    company_size: Mapped[str | None] = mapped_column(String(30), nullable=True)
    company_website: Mapped[str | None] = mapped_column(String(300), nullable=True)
    company_location: Mapped[str | None] = mapped_column(String(120), nullable=True)

    # Titular corto, p. ej. "Estudiante de Sistemas · Flutter".
    headline: Mapped[str | None] = mapped_column(String(160), nullable=True)

    # Habilidades visibles en el perfil (lista de textos cortos).
    skills: Mapped[list[str] | None] = mapped_column(
        JSONB,
        nullable=True,
    )

    is_private: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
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

    user: Mapped["User"] = relationship(
        back_populates="profile",
    )
