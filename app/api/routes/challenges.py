"""Retos de empresas: participar, ver los trabajos y elegir ganadores.

Se publican con POST /publications (type="challenge"). Mientras dura el plazo
los estudiantes mandan o corrigen su trabajo, que solo ve la empresa. Al
terminar, la empresa elige hasta 3 ganadores y ellos reciben una insignia.
"""

import uuid
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.dependencies import get_current_user
from app.core.rate_limit import rate_limit
from app.db.session import get_db_session
from app.models.challenge import ChallengeBadge, ChallengeSubmission
from app.models.notification import Notification
from app.models.publication import Publication
from app.models.user import User
from app.schemas.publication import PublicationMediaItem, PublicationResponse
from app.services import media_service
from app.services.publication_interaction_service import build_publication_response
from app.services.publication_service import (
    can_user_view_publication,
    get_publication_by_id,
)
from app.services.safety_service import blocked_ids_query

router = APIRouter(prefix="/challenges", tags=["Challenges"])

MAX_WINNERS = 3
MAX_IMAGES = 4


# =====================================================
# ESQUEMAS
# =====================================================
class SubmissionIn(BaseModel):
    text: str = Field(min_length=20, max_length=3000)
    link: str | None = Field(default=None, max_length=500)
    media_items: list[PublicationMediaItem] = Field(
        default_factory=list, max_length=MAX_IMAGES
    )

    @field_validator("text", mode="before")
    @classmethod
    def strip_text(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("link")
    @classmethod
    def check_link(cls, value: str | None) -> str | None:
        value = (value or "").strip()
        if not value:
            return None
        if "://" not in value:
            value = f"https://{value}"
        parsed = urlparse(value)
        if (
            parsed.scheme not in ("http", "https")
            or "." not in (parsed.hostname or "")
            or any(c.isspace() for c in value)
            or len(value) > 500
        ):
            raise ValueError("Escribe un enlace válido.")
        return value

    @field_validator("media_items")
    @classmethod
    def only_images(
        cls, value: list[PublicationMediaItem]
    ) -> list[PublicationMediaItem]:
        if any(item.type != "image" or not item.url for item in value):
            raise ValueError("Solo se pueden adjuntar fotos.")
        return value


class SubmissionOut(BaseModel):
    id: uuid.UUID
    student_id: uuid.UUID
    student_name: str
    student_photo: str | None = None
    career: str | None = None
    university: str | None = None
    text: str
    link: str | None = None
    media_items: list[PublicationMediaItem] = []
    is_winner: bool
    updated_at: datetime


class ReceivedSubmissionOut(SubmissionOut):
    """Como lo ve la empresa: con el montón en que lo clasificó."""

    pile: str | None = None


class PileIn(BaseModel):
    pile: Literal["finalist", "maybe", "no"] | None


class ChallengeOut(BaseModel):
    publication: PublicationResponse
    my_submission: SubmissionOut | None = None
    # Al terminar, los trabajos ganadores son públicos.
    winners: list[SubmissionOut] = []


class FinishIn(BaseModel):
    winner_ids: list[uuid.UUID] = Field(max_length=MAX_WINNERS)


def _out(submission: ChallengeSubmission) -> SubmissionOut:
    student = submission.student
    profile = student.profile
    return SubmissionOut(
        id=submission.id,
        student_id=student.id,
        student_name=f"{student.first_name} {student.last_name}".strip(),
        student_photo=profile.profile_image_base64 if profile else None,
        career=profile.career if profile else None,
        university=profile.university if profile else None,
        text=submission.text,
        link=submission.link,
        media_items=submission.media_items or [],
        is_winner=submission.is_winner,
        updated_at=submission.updated_at,
    )


def _received(submission: ChallengeSubmission) -> ReceivedSubmissionOut:
    return ReceivedSubmissionOut(**_out(submission).model_dump(), pile=submission.pile)


# =====================================================
# CONSULTAS
# =====================================================
async def _challenge(
    session: AsyncSession, challenge_id: uuid.UUID, user: User
) -> Publication:
    publication = await get_publication_by_id(session, challenge_id)
    if (
        publication is None
        or publication.type != "challenge"
        or not await can_user_view_publication(session, publication, user.id)
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Este reto ya no está.")
    return publication


async def _my_challenge(
    session: AsyncSession, challenge_id: uuid.UUID, user: User
) -> Publication:
    publication = await _challenge(session, challenge_id, user)
    if publication.author_id != user.id:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Solo la empresa que publicó el reto."
        )
    return publication


async def _open_challenge(
    session: AsyncSession, challenge_id: uuid.UUID, user: User
) -> Publication:
    publication = await _challenge(session, challenge_id, user)
    if user.account_type == "company":
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Las empresas no participan en retos."
        )
    if publication.closed_at is not None or publication.deadline_at <= datetime.now(
        UTC
    ):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "El reto ya terminó.")
    return publication


def _submissions(publication_id: uuid.UUID):
    return (
        select(ChallengeSubmission)
        .join(User, User.id == ChallengeSubmission.student_id)
        .options(selectinload(ChallengeSubmission.student).selectinload(User.profile))
        .where(
            ChallengeSubmission.publication_id == publication_id,
            User.is_active.is_(True),
        )
        .order_by(ChallengeSubmission.created_at)
    )


async def _submission_of(
    session: AsyncSession, publication_id: uuid.UUID, student_id: uuid.UUID
) -> ChallengeSubmission | None:
    result = await session.execute(
        _submissions(publication_id)
        .where(ChallengeSubmission.student_id == student_id)
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


def _media_urls(submission: ChallengeSubmission) -> list[str]:
    return [item["url"] for item in submission.media_items or [] if item.get("url")]


# =====================================================
# VER
# =====================================================
@router.get("/{challenge_id}", response_model=ChallengeOut, summary="Ver un reto")
async def get_challenge(
    challenge_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ChallengeOut:
    publication = await _challenge(session, challenge_id, current_user)
    mine = await _submission_of(session, publication.id, current_user.id)
    winners = await session.execute(
        _submissions(publication.id).where(
            ChallengeSubmission.is_winner.is_(True),
            ChallengeSubmission.student_id.not_in(blocked_ids_query(current_user.id)),
        )
    )
    return ChallengeOut(
        publication=await build_publication_response(
            session, publication, current_user.id
        ),
        my_submission=_out(mine) if mine else None,
        winners=[_out(item) for item in winners.scalars().all()],
    )


@router.get(
    "/{challenge_id}/submissions",
    response_model=list[ReceivedSubmissionOut],
    summary="Trabajos recibidos (solo la empresa)",
)
async def list_submissions(
    challenge_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[ReceivedSubmissionOut]:
    publication = await _my_challenge(session, challenge_id, current_user)
    result = await session.execute(
        _submissions(publication.id).where(
            ChallengeSubmission.student_id.not_in(blocked_ids_query(current_user.id))
        )
    )
    return [_received(item) for item in result.scalars().all()]


@router.patch(
    "/{challenge_id}/submissions/{submission_id}",
    response_model=ReceivedSubmissionOut,
    summary="Clasificar un trabajo (privado de la empresa)",
)
async def classify_submission(
    challenge_id: uuid.UUID,
    submission_id: uuid.UUID,
    data: PileIn,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ReceivedSubmissionOut:
    publication = await _my_challenge(session, challenge_id, current_user)
    if publication.closed_at is not None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Este reto ya terminó.")
    result = await session.execute(
        update(ChallengeSubmission)
        .where(
            ChallengeSubmission.id == submission_id,
            ChallengeSubmission.publication_id == publication.id,
        )
        # Clasificar no cambia la fecha del trabajo.
        .values(pile=data.pile, updated_at=ChallengeSubmission.updated_at)
        .returning(ChallengeSubmission.student_id)
    )
    student_id = result.scalar_one_or_none()
    if student_id is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Ese trabajo ya no está.")
    await session.commit()
    submission = await _submission_of(session, publication.id, student_id)
    if submission is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Ese trabajo ya no está.")
    return _received(submission)


# =====================================================
# PARTICIPAR
# =====================================================
@router.put(
    "/{challenge_id}/submission",
    response_model=SubmissionOut,
    summary="Mandar o corregir mi trabajo",
    dependencies=[Depends(rate_limit("challenge_submission", 20, 600))],
)
async def save_submission(
    challenge_id: uuid.UUID,
    data: SubmissionIn,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> SubmissionOut:
    publication = await _open_challenge(session, challenge_id, current_user)
    submission = await _submission_of(session, publication.id, current_user.id)
    media = [item.model_dump(exclude_none=True) for item in data.media_items]
    unused: list[str] = []

    if submission is None:
        session.add(
            ChallengeSubmission(
                publication_id=publication.id,
                student_id=current_user.id,
                text=data.text,
                link=data.link,
                media_items=media,
            )
        )
        session.add(
            Notification(
                user_id=publication.author_id,
                type="challenge",
                title="Nuevo participante",
                message=f"{current_user.first_name} {current_user.last_name}".strip()
                + f" participa en «{publication.title}».",
                related_user_id=current_user.id,
                related_publication_id=publication.id,
                is_read=False,
            )
        )
    else:
        kept = {item["url"] for item in media}
        unused = [url for url in _media_urls(submission) if url not in kept]
        submission.text = data.text
        submission.link = data.link
        submission.media_items = media
        # Cambió: la empresa debe volver a verlo.
        submission.pile = None

    await session.commit()
    await media_service.destroy(media_service.owned(unused, current_user.id))
    return _out(await _submission_of(session, publication.id, current_user.id))


@router.delete(
    "/{challenge_id}/submission",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Retirar mi trabajo",
)
async def withdraw_submission(
    challenge_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    publication = await _open_challenge(session, challenge_id, current_user)
    submission = await _submission_of(session, publication.id, current_user.id)
    if submission is None:
        return
    urls = _media_urls(submission)
    await session.execute(
        delete(ChallengeSubmission).where(ChallengeSubmission.id == submission.id)
    )
    await session.commit()
    await media_service.destroy(media_service.owned(urls, current_user.id))


# =====================================================
# ELEGIR GANADORES
# =====================================================
@router.post(
    "/{challenge_id}/finish",
    response_model=ChallengeOut,
    summary="Elegir ganadores y cerrar el reto (no se puede deshacer)",
)
async def finish_challenge(
    challenge_id: uuid.UUID,
    data: FinishIn,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ChallengeOut:
    publication = await _my_challenge(session, challenge_id, current_user)
    # Dos toques seguidos no deben repartir insignias dos veces.
    await session.refresh(publication, ["closed_at"], with_for_update=True)
    if publication.closed_at is not None:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Este reto ya tiene resultado."
        )
    if publication.deadline_at > datetime.now(UTC):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Podrás elegir ganadores cuando termine el plazo.",
        )

    submissions = (
        (
            await session.execute(
                _submissions(publication.id).where(
                    ChallengeSubmission.student_id.not_in(
                        blocked_ids_query(current_user.id)
                    )
                )
            )
        )
        .scalars()
        .all()
    )
    chosen = set(data.winner_ids)
    if chosen - {item.id for item in submissions}:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Uno de los trabajos ya no está."
        )

    publication.closed_at = datetime.now(UTC)
    company = f"{current_user.first_name} {current_user.last_name}".strip()
    for item in submissions:
        won = item.id in chosen
        item.is_winner = won
        if won:
            session.add(
                ChallengeBadge(
                    user_id=item.student_id,
                    publication_id=publication.id,
                    challenge_title=publication.title,
                    company_name=company,
                )
            )
        session.add(
            Notification(
                user_id=item.student_id,
                type="challenge",
                title="¡Ganaste el reto!" if won else "El reto terminó",
                message=(
                    f"{company} eligió tu trabajo en «{publication.title}». "
                    "Ya tienes la insignia en tu perfil."
                    if won
                    else f"{company} ya dio el resultado de «{publication.title}». "
                    "¡Gracias por participar!"
                ),
                related_user_id=current_user.id,
                related_publication_id=publication.id,
                is_read=False,
            )
        )
    my_id = current_user.id
    await session.commit()
    session.expire_all()
    me = await session.get(User, my_id)
    return await get_challenge(challenge_id, me, session)


# =====================================================
# PARA OTRAS RUTAS
# =====================================================
async def badges_of(session: AsyncSession, user_id: uuid.UUID) -> list[dict]:
    result = await session.execute(
        select(ChallengeBadge)
        .where(ChallengeBadge.user_id == user_id)
        .order_by(ChallengeBadge.created_at.desc())
    )
    return [
        {
            "challenge_id": str(b.publication_id) if b.publication_id else None,
            "title": b.challenge_title,
            "company": b.company_name,
            "date": b.created_at.isoformat(),
        }
        for b in result.scalars().all()
    ]
