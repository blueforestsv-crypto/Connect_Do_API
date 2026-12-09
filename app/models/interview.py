"""Entrevista de una postulación: la empresa propone y el estudiante elige."""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, SmallInteger, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Interview(Base):
    __tablename__ = "interviews"

    # Una por postulación: volver a proponer reemplaza la anterior.
    application_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("applications.id", ondelete="CASCADE"),
        primary_key=True,
    )
    # proposed | confirmed | declined | cancelled
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    # Horarios propuestos (ISO, en UTC).
    slots: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    # El que eligió el estudiante.
    starts_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    # video | in_person | phone
    mode: Mapped[str] = mapped_column(String(10), nullable=False)
    # Enlace, dirección o teléfono.
    place: Mapped[str | None] = mapped_column(String(300), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Recordatorios enviados: 0 ninguno, 1 el del día antes, 2 el de la hora.
    reminded: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=0, server_default="0"
    )
    # Lo que dijo el estudiante al no poder.
    reply: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
