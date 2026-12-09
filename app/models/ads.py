"""Campañas de anuncios, como en Meta: campaña → conjunto de anuncios → anuncio.

Las métricas se guardan sumadas por anuncio y por día (no una fila por vista),
para no gastar espacio en la base.
"""

import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class Campaign(Base):
    __tablename__ = "campaigns"
    __table_args__ = (
        CheckConstraint(
            "objective IN ('reach', 'applications', 'followers')",
            name="ck_campaigns_objective",
        ),
        CheckConstraint(
            "status IN ('in_review', 'active', 'paused', 'rejected', 'ended')",
            name="ck_campaigns_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    company_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    objective: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="in_review", index=True
    )
    # Por qué se rechazó (lo escribe el moderador).
    review_note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    ad_set: Mapped["AdSet"] = relationship(
        back_populates="campaign",
        uselist=False,
        lazy="selectin",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class AdSet(Base):
    """Presupuesto, fechas, público y ubicaciones."""

    __tablename__ = "ad_sets"
    __table_args__ = (
        CheckConstraint(
            "budget_type IN ('daily', 'total')", name="ck_ad_sets_budget_type"
        ),
        CheckConstraint("budget_cents > 0", name="ck_ad_sets_budget_positive"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    campaign_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("campaigns.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    budget_type: Mapped[str] = mapped_column(String(10), nullable=False)
    budget_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # Vacío = todos.
    universities: Mapped[list[str]] = mapped_column(
        ARRAY(String(150)), nullable=False, server_default="{}"
    )
    careers: Mapped[list[str]] = mapped_column(
        ARRAY(String(150)), nullable=False, server_default="{}"
    )
    academic_levels: Mapped[list[str]] = mapped_column(
        ARRAY(String(100)), nullable=False, server_default="{}"
    )
    # feed | jobs
    placements: Mapped[list[str]] = mapped_column(
        ARRAY(String(10)), nullable=False, server_default="{feed}"
    )

    campaign: Mapped[Campaign] = relationship(back_populates="ad_set")
    ad: Mapped["Ad"] = relationship(
        back_populates="ad_set",
        uselist=False,
        lazy="selectin",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class Ad(Base):
    """El anuncio: una publicación de la empresa que se promociona."""

    __tablename__ = "ads"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    ad_set_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ad_sets.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    publication_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("publications.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    ad_set: Mapped[AdSet] = relationship(back_populates="ad")


class AdDailyStat(Base):
    __tablename__ = "ad_daily_stats"

    ad_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ads.id", ondelete="CASCADE"),
        primary_key=True,
    )
    # Día en hora de El Salvador.
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    impressions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    clicks: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # En milésimas de centavo: una vista cuesta ADS_CPM_CENTS milésimas.
    spend_millicents: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
