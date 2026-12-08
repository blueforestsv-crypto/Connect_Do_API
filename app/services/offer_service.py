"""Compatibilidad con una oferta y plazo de respuesta de las empresas."""

import re
import unicodedata
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.application import Application

# Con menos casos, el porcentaje de respuesta no dice nada.
MIN_RESPONSES_TO_SHOW = 3

# Estados que sí son una respuesta ("reviewed" solo dice que la vieron).
ANSWER_STATUSES = ("contacted", "interview", "selected", "rejected")


def clean_skills(value: Iterable[str] | None) -> list[str]:
    """Sin espacios de más, vacíos ni repetidas."""
    result: dict[str, str] = {}
    for skill in value or []:
        skill = " ".join(str(skill).split())[:50]
        if skill:
            result.setdefault(skill.casefold(), skill)
    return list(result.values())


def _words(skill: str) -> frozenset[str]:
    """ "Inglés Avanzado" -> {ingles, avanzado}; conserva C++ y C#."""
    text = unicodedata.normalize("NFD", skill.casefold())
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    words = set(re.findall(r"[^\W_]+[+#]*", text))
    # "React.js" y "React" son lo mismo.
    return frozenset(words - {"js"} or words)


def match_skills(wanted: list[str] | None, mine: list[str] | None) -> dict | None:
    """Cuánto cumple una persona lo que pide una oferta. None si no pide nada.

    Quien tiene "Excel avanzado" cumple "Excel", pero no al revés.
    """
    wanted = clean_skills(wanted)
    if not wanted:
        return None
    have = [_words(skill) for skill in clean_skills(mine)]
    matched, missing = [], []
    for skill in wanted:
        needed = _words(skill)
        ok = bool(needed) and any(needed <= words for words in have)
        (matched if ok else missing).append(skill)
    return {
        "percent": round(100 * len(matched) / len(wanted)),
        "matched": matched,
        "missing": missing,
    }


def mark_answered(application: Application) -> None:
    """Guarda cuándo respondió la empresa (solo la primera vez)."""
    if application.responded_at is None and application.status in ANSWER_STATUSES:
        application.responded_at = datetime.now(UTC)


async def response_rate(session: AsyncSession, company_id: uuid.UUID) -> int | None:
    """Porcentaje de veces que la empresa respondió dentro de su plazo.

    Cuenta las postulaciones con plazo que ya se respondieron o se vencieron.
    """
    now = datetime.now(UTC)
    on_time, total = (
        await session.execute(
            select(
                func.count().filter(Application.responded_at <= Application.respond_by),
                func.count(),
            ).where(
                Application.company_id == company_id,
                Application.respond_by.is_not(None),
                or_(
                    Application.responded_at.is_not(None),
                    Application.respond_by < now,
                ),
            )
        )
    ).one()
    if total < MIN_RESPONSES_TO_SHOW:
        return None
    return round(100 * on_time / total)


async def overdue_count(session: AsyncSession, company_id: uuid.UUID) -> int:
    """Postulaciones sin responder a las que ya se les pasó el plazo."""
    return (
        await session.execute(
            select(func.count()).where(
                Application.company_id == company_id,
                Application.responded_at.is_(None),
                Application.respond_by < datetime.now(UTC),
            )
        )
    ).scalar_one()
