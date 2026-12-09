"""La del día: respuestas (solo de los últimos días) y rachas."""

import uuid
from datetime import date

from sqlalchemy import Date, ForeignKey, Integer, SmallInteger
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class DailyAnswer(Base):
    """Una por persona y día. Se borran las de hace más de una semana (la
    racha guarda lo importante), así la tabla no crece."""

    __tablename__ = "daily_answers"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    # Día en hora de El Salvador.
    day: Mapped[date] = mapped_column(Date, primary_key=True, index=True)
    option: Mapped[int] = mapped_column(SmallInteger, nullable=False)


class DailyStreak(Base):
    __tablename__ = "daily_streaks"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    current: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    best: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_day: Mapped[date] = mapped_column(Date, nullable=False)
