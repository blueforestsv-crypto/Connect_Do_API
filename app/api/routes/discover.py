"""Descubrir talento: cada día, unas cuantas cartas de estudiantes compatibles.

Las cartas van a ciegas: sin nombre, foto ni universidad. La empresa pasa,
guarda o invita; solo entonces sabe quién es. La invitación es un aviso: el
estudiante decide si se postula. Solo aparecen perfiles públicos.
"""

import uuid
from datetime import UTC, datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import String, cast, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.routes.company import require_company
from app.api.routes.professional import JOB_TYPES
from app.db.session import get_db_session
from app.models.application import Application
from app.models.challenge import ChallengeBadge, ChallengeSubmission
from app.models.notification import Notification
from app.models.professional import ProfileEntry
from app.models.profile import Profile
from app.models.publication import Publication
from app.models.talent import TalentDecision
from app.models.user import User
from app.services.offer_service import match_skills
from app.services.safety_service import blocked_ids_query

router = APIRouter(prefix="/company/discover", tags=["Company"])

DAILY_CARDS = 10
# A quien se dejó pasar, vuelve a salir después de un tiempo.
PASSED_RETURNS_AFTER = timedelta(days=60)
# De cuántos perfiles recientes se eligen los más compatibles.
POOL = 500
MAX_ENTRIES = 4

# El día empieza a medianoche de El Salvador (no cambia de hora).
_LOCAL = timezone(timedelta(hours=-6))


# =====================================================
# ESQUEMAS
# =====================================================
class CardBadge(BaseModel):
    title: str
    company: str


class TalentCardOut(BaseModel):
    """Sin nada que diga quién es (salvo el id, para poder decidir)."""

    id: uuid.UUID
    career: str | None = None
    academic_level: str | None = None
    skills: list[str] = []
    # Experiencia, proyectos…: solo los títulos.
    entries: list[str] = []
    badges: list[CardBadge] = []
    # Compatibilidad con la vacante o el reto que mejor le queda.
    match_percent: int | None = None
    matched: list[str] = []
    best_publication_id: uuid.UUID | None = None


class InviteOption(BaseModel):
    id: uuid.UUID
    title: str
    type: str


class DiscoverOut(BaseModel):
    cards: list[TalentCardOut]
    daily_limit: int = DAILY_CARDS
    # Cartas que aún se pueden decidir hoy.
    remaining: int
    # Vacantes y retos abiertos a los que se puede invitar.
    options: list[InviteOption]


class DecisionIn(BaseModel):
    decision: Literal["passed", "saved", "invited"]
    publication_id: uuid.UUID | None = None


class PersonOut(BaseModel):
    """Ya decidido: se sabe quién es."""

    id: uuid.UUID
    name: str
    photo: str | None = None
    career: str | None = None
    university: str | None = None
    skills: list[str] = []
    decision: str
    publication_id: uuid.UUID | None = None
    publication_title: str | None = None
    # Invitado que ya se postuló (o participó en el reto).
    responded: bool = False


# =====================================================
# CONSULTAS
# =====================================================
def _today() -> datetime:
    return datetime.now(_LOCAL).replace(hour=0, minute=0, second=0, microsecond=0)


def _eligible(company_id: uuid.UUID):
    """Estudiantes que pueden aparecer: activos, públicos y sin bloqueo."""
    return (
        User.account_type == "student",
        User.is_active.is_(True),
        User.id.not_in(blocked_ids_query(company_id)),
        Profile.is_private.is_(False),
    )


async def _remaining(session: AsyncSession, company_id: uuid.UUID) -> int:
    used = (
        await session.execute(
            select(func.count()).where(
                TalentDecision.company_id == company_id,
                TalentDecision.created_at >= _today(),
            )
        )
    ).scalar_one()
    return max(0, DAILY_CARDS - used)


async def _open_publications(
    session: AsyncSession, company_id: uuid.UUID
) -> list[Publication]:
    """Vacantes y retos a los que hoy se puede invitar."""
    result = await session.execute(
        select(Publication)
        .where(
            Publication.author_id == company_id,
            Publication.is_active.is_(True),
            Publication.closed_at.is_(None),
            Publication.visibility == "public",
            or_(
                Publication.type.in_(JOB_TYPES),
                (Publication.type == "challenge")
                & (Publication.deadline_at > datetime.now(UTC)),
            ),
        )
        .order_by(Publication.created_at.desc())
    )
    return list(result.scalars().all())


async def _candidates(
    session: AsyncSession, company_id: uuid.UUID, student_id: uuid.UUID | None = None
) -> list[tuple[uuid.UUID, Profile]]:
    """A quiénes les puede salir carta a esta empresa."""
    already = select(TalentDecision.student_id).where(
        TalentDecision.company_id == company_id,
        or_(
            TalentDecision.decision != "passed",
            TalentDecision.created_at > datetime.now(UTC) - PASSED_RETURNS_AFTER,
        ),
    )
    applied = select(Application.student_id).where(Application.company_id == company_id)
    query = (
        select(User.id, Profile)
        .join(Profile, Profile.user_id == User.id)
        .where(
            *_eligible(company_id),
            User.id.not_in(already),
            User.id.not_in(applied),
            # Una carta sin nada que mostrar no sirve.
            or_(
                Profile.career.is_not(None) & (Profile.career != ""),
                cast(Profile.skills, String).like('["%'),  # lista con algo
            ),
        )
        .order_by(Profile.updated_at.desc(), User.id)
        .limit(POOL)
    )
    if student_id is not None:
        query = query.where(User.id == student_id)
    return [(user_id, profile) for user_id, profile in (await session.execute(query))]


async def _people(
    session: AsyncSession, company_id: uuid.UUID, student_id: uuid.UUID | None = None
) -> list[PersonOut]:
    """Guardados e invitados (o uno en particular, aunque se dejara pasar)."""
    query = (
        select(TalentDecision, User, Profile, Publication)
        .join(User, User.id == TalentDecision.student_id)
        .join(Profile, Profile.user_id == User.id)
        .outerjoin(Publication, Publication.id == TalentDecision.publication_id)
        .where(TalentDecision.company_id == company_id, *_eligible(company_id))
        .order_by(TalentDecision.created_at.desc())
    )
    if student_id is not None:
        query = query.where(TalentDecision.student_id == student_id)
    else:
        query = query.where(TalentDecision.decision != "passed")
    rows = (await session.execute(query)).all()

    # (estudiante, publicación) de quienes ya respondieron a la invitación.
    responded: set[tuple[uuid.UUID, uuid.UUID]] = set()
    ids = [d.publication_id for d, *_ in rows if d.publication_id]
    if ids:
        for model in (Application, ChallengeSubmission):
            found = await session.execute(
                select(model.student_id, model.publication_id).where(
                    model.publication_id.in_(ids)
                )
            )
            responded.update((s, p) for s, p in found.all())

    return [
        PersonOut(
            id=user.id,
            name=f"{user.first_name} {user.last_name}".strip(),
            photo=profile.profile_image_base64 or profile.avatar_url,
            career=profile.career,
            university=profile.university,
            skills=profile.skills or [],
            decision=decision.decision,
            publication_id=decision.publication_id,
            publication_title=publication.title if publication else None,
            responded=(user.id, decision.publication_id) in responded,
        )
        for decision, user, profile, publication in rows
    ]


# =====================================================
# CARTAS DEL DÍA
# =====================================================
@router.get("", response_model=DiscoverOut, summary="Mis cartas de hoy")
async def discover(
    company: User = Depends(require_company),
    session: AsyncSession = Depends(get_db_session),
) -> DiscoverOut:
    remaining = await _remaining(session, company.id)
    publications = await _open_publications(session, company.id)
    options = [InviteOption(id=p.id, title=p.title, type=p.type) for p in publications]
    if remaining == 0:
        return DiscoverOut(cards=[], remaining=0, options=options)

    ranked = []
    for student_id, profile in await _candidates(session, company.id):
        best, best_id = None, None
        for publication in publications:
            match = match_skills(publication.skills, profile.skills)
            if match and (best is None or match["percent"] > best["percent"]):
                best, best_id = match, publication.id
        ranked.append((student_id, profile, best, best_id))

    badges: dict[uuid.UUID, list[CardBadge]] = {}
    for badge in (
        await session.execute(
            select(ChallengeBadge).where(
                ChallengeBadge.user_id.in_([row[0] for row in ranked])
            )
        )
    ).scalars():
        badges.setdefault(badge.user_id, []).append(
            CardBadge(title=badge.challenge_title, company=badge.company_name)
        )

    # Primero lo más compatible; luego quien ha ganado retos y quien muestra más.
    ranked.sort(
        key=lambda row: (
            -(row[2]["percent"] if row[2] else 0),
            -len(badges.get(row[0], [])),
            -len(row[1].skills or []),
            str(row[0]),
        )
    )
    ranked = ranked[:remaining]

    entries: dict[uuid.UUID, list[str]] = {}
    for user_id, title in (
        await session.execute(
            select(ProfileEntry.user_id, ProfileEntry.title)
            .where(ProfileEntry.user_id.in_([row[0] for row in ranked]))
            .order_by(ProfileEntry.created_at.desc())
        )
    ).all():
        entries.setdefault(user_id, []).append(title)

    return DiscoverOut(
        cards=[
            TalentCardOut(
                id=student_id,
                career=profile.career or None,
                academic_level=profile.academic_level or None,
                skills=profile.skills or [],
                entries=entries.get(student_id, [])[:MAX_ENTRIES],
                badges=badges.get(student_id, []),
                match_percent=match["percent"] if match else None,
                matched=match["matched"] if match else [],
                best_publication_id=best_id if match and match["percent"] else None,
            )
            for student_id, profile, match, best_id in ranked
        ],
        remaining=remaining,
        options=options,
    )


@router.get(
    "/people", response_model=list[PersonOut], summary="Talento guardado e invitado"
)
async def people(
    company: User = Depends(require_company),
    session: AsyncSession = Depends(get_db_session),
) -> list[PersonOut]:
    return await _people(session, company.id)


@router.put(
    "/{student_id}", response_model=PersonOut | None, summary="Pasar, guardar o invitar"
)
async def decide(
    student_id: uuid.UUID,
    data: DecisionIn,
    company: User = Depends(require_company),
    session: AsyncSession = Depends(get_db_session),
) -> PersonOut | None:
    # Una decisión a la vez: así no se salta el límite ni se invita dos veces.
    await session.execute(
        select(User.id).where(User.id == company.id).with_for_update()
    )
    current = await session.get(TalentDecision, (company.id, student_id))

    if current is not None and current.decision == "invited":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Ya invitaste a esta persona.")

    if current is None or current.decision == "passed":
        # Carta nueva (o que volvió a salir).
        if not await _candidates(session, company.id, student_id):
            raise HTTPException(
                status.HTTP_404_NOT_FOUND, "Esta carta ya no está disponible."
            )
        if await _remaining(session, company.id) == 0:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, "Ya viste todas tus cartas de hoy."
            )
    elif not await _people(session, company.id, student_id):
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "Este perfil ya no está disponible."
        )

    publication = None
    if data.decision == "invited":
        publication = next(
            (
                p
                for p in await _open_publications(session, company.id)
                if p.id == data.publication_id
            ),
            None,
        )
        if publication is None:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, "Elige una vacante o un reto abierto."
            )

    if current is None:
        current = TalentDecision(company_id=company.id, student_id=student_id)
        session.add(current)
    elif current.decision == "passed":
        current.created_at = datetime.now(UTC)
    current.decision = data.decision
    current.publication_id = publication.id if publication else None

    if publication is not None:
        name = f"{company.first_name} {company.last_name}".strip()
        what = (
            f"participes en el reto «{publication.title}»"
            if publication.type == "challenge"
            else f"te postules a «{publication.title}»"
        )
        session.add(
            Notification(
                user_id=student_id,
                # Este tipo ya abre la publicación en todas las versiones.
                type="opportunity",
                title="¡Una empresa se fijó en ti!",
                message=f"{name} quiere que {what}.",
                related_user_id=company.id,
                related_publication_id=publication.id,
                is_read=False,
            )
        )

    await session.commit()
    if data.decision == "passed":
        # A quien se deja pasar no se le descubre.
        return None
    return (await _people(session, company.id, student_id))[0]


@router.delete(
    "/{student_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Deshacer (una carta de hoy) o quitar de guardados",
)
async def undo(
    student_id: uuid.UUID,
    company: User = Depends(require_company),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    current = await session.get(TalentDecision, (company.id, student_id))
    if current is None:
        return
    if current.decision == "invited":
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "La invitación ya le llegó: no se deshace."
        )
    if current.created_at >= _today():
        # De hoy: la carta vuelve al mazo.
        await session.execute(
            delete(TalentDecision).where(
                TalentDecision.company_id == company.id,
                TalentDecision.student_id == student_id,
            )
        )
    else:
        current.decision = "passed"
    await session.commit()
