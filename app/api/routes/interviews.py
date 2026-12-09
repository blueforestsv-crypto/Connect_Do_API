"""Agendar entrevistas.

La empresa propone hasta 3 horarios, el estudiante elige uno (o dice que
ninguno le queda) y nadie más puede tomar esa hora con la misma empresa.
"""

import uuid
from datetime import UTC, datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import AwareDatetime, BaseModel, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_user
from app.api.routes.applications import (
    _get_application_with_relations,
    _get_full_name,
)
from app.db.session import get_db_session
from app.models.application import Application
from app.models.interview import Interview
from app.models.notification import Notification
from app.models.publication import Publication
from app.models.user import User
from app.schemas.application import ApplicationResponse
from app.services.offer_service import mark_answered

router = APIRouter(prefix="/applications", tags=["Interviews"])

MAX_DAYS_AHEAD = 90
# Para los avisos: hora de El Salvador (no cambia en el año).
_LOCAL = timezone(timedelta(hours=-6))
_DAYS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")


class InterviewIn(BaseModel):
    slots: list[AwareDatetime] = Field(min_length=1, max_length=3)
    duration_minutes: Literal[15, 30, 45, 60, 90] = 30
    mode: Literal["video", "in_person", "phone"]
    place: str | None = Field(default=None, max_length=300)
    note: str | None = Field(default=None, max_length=500)

    @field_validator("place", "note")
    @classmethod
    def _clean(cls, value: str | None) -> str | None:
        return (value or "").strip() or None

    @field_validator("slots")
    @classmethod
    def _valid_slots(cls, value: list[datetime]) -> list[datetime]:
        now = datetime.now(UTC)
        slots = sorted({s.astimezone(UTC).replace(microsecond=0) for s in value})
        if slots[0] <= now:
            raise ValueError("Los horarios deben ser futuros.")
        if slots[-1] > now + timedelta(days=MAX_DAYS_AHEAD):
            raise ValueError("Elige horarios dentro de los próximos 3 meses.")
        return slots

    @model_validator(mode="after")
    def _needs_place(self) -> "InterviewIn":
        if self.mode == "in_person" and not self.place:
            raise ValueError("Escribe la dirección de la entrevista.")
        return self


class AnswerIn(BaseModel):
    # El horario elegido, o vacío si no puede.
    slot: AwareDatetime | None = None
    reply: str | None = Field(default=None, max_length=500)


def _when(moment: datetime) -> str:
    local = moment.astimezone(_LOCAL)
    hour = local.hour % 12 or 12
    half = "a. m." if local.hour < 12 else "p. m."
    return (
        f"{_DAYS[local.weekday()]} {local.day}/{local.month} "
        f"a las {hour}:{local.minute:02d} {half}"
    )


async def _load(
    session: AsyncSession, application_id: uuid.UUID, user: User, side: str
) -> tuple[Application, Interview | None]:
    """La postulación (si es mía) y su entrevista, con la agenda bloqueada."""
    application = await session.get(Application, application_id)
    if application is None or getattr(application, side) != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "La postulación no existe.")
    # Un cambio a la vez por empresa: así no se da dos veces la misma hora.
    await session.execute(
        select(User.id).where(User.id == application.company_id).with_for_update()
    )
    interview = await session.get(Interview, application_id, populate_existing=True)
    return application, interview


async def _is_busy(
    session: AsyncSession, application: Application, start: datetime, minutes: int
) -> bool:
    """Si la empresa ya tiene otra entrevista confirmada a esa hora."""
    rows = await session.execute(
        select(Interview.starts_at, Interview.duration_minutes)
        .join(Application, Application.id == Interview.application_id)
        .where(
            Application.company_id == application.company_id,
            Interview.application_id != application.id,
            Interview.status == "confirmed",
            Interview.starts_at.between(
                start - timedelta(hours=3), start + timedelta(hours=3)
            ),
        )
    )
    end = start + timedelta(minutes=minutes)
    return any(
        start < other + timedelta(minutes=length) and other < end
        for other, length in rows.all()
    )


async def _notify(
    session: AsyncSession, application: Application, sender: User, text: str
) -> None:
    """Avisa a la otra parte. `text` usa {name} y {title}."""
    publication = await session.get(Publication, application.publication_id)
    to_student = sender.id == application.company_id
    session.add(
        Notification(
            user_id=application.student_id if to_student else application.company_id,
            # Tipos que todas las versiones de la app ya saben abrir.
            type="application_status" if to_student else "application_new",
            title="Entrevista",
            message=text.format(
                name=_get_full_name(sender),
                title=publication.title if publication else "una oportunidad",
            ),
            related_user_id=sender.id,
            related_publication_id=application.publication_id,
            is_read=False,
        )
    )


@router.put(
    "/{application_id}/interview",
    response_model=ApplicationResponse,
    summary="Proponer horarios (empresa)",
)
async def propose(
    application_id: uuid.UUID,
    data: InterviewIn,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ApplicationResponse:
    application, interview = await _load(
        session, application_id, current_user, "company_id"
    )
    if application.status == "rejected":
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Esta postulación está descartada. Cámbiala de etapa primero.",
        )
    for slot in data.slots:
        if await _is_busy(session, application, slot, data.duration_minutes):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"Ya tienes otra entrevista el {_when(slot)}.",
            )

    again = interview is not None and interview.status in ("proposed", "confirmed")
    if interview is None:
        interview = Interview(application_id=application.id)
        session.add(interview)
    interview.status = "proposed"
    interview.slots = [slot.isoformat() for slot in data.slots]
    interview.starts_at = None
    interview.duration_minutes = data.duration_minutes
    interview.mode = data.mode
    interview.place = data.place
    interview.note = data.note
    interview.reply = None

    if application.status != "selected":
        application.status = "interview"
    mark_answered(application)

    await _notify(
        session,
        application,
        current_user,
        "{name} cambió los horarios de tu entrevista para «{title}». Elige uno."
        if again
        else "¡{name} quiere entrevistarte para «{title}»! Elige tu horario.",
    )
    await session.commit()
    return await _get_application_with_relations(session, application_id)


@router.post(
    "/{application_id}/interview/answer",
    response_model=ApplicationResponse,
    summary="Elegir horario o decir que no puedo (estudiante)",
)
async def answer(
    application_id: uuid.UUID,
    data: AnswerIn,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ApplicationResponse:
    application, interview = await _load(
        session, application_id, current_user, "student_id"
    )
    if interview is None or interview.status not in ("proposed", "confirmed"):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Esta entrevista ya no está disponible."
        )

    if data.slot is None:
        was_confirmed = interview.status == "confirmed"
        interview.status = "declined"
        interview.starts_at = None
        interview.reply = (data.reply or "").strip() or None
        text = (
            "{name} ya no podrá asistir a la entrevista para «{title}»."
            if was_confirmed
            else "{name} no puede en los horarios de entrevista para «{title}»."
        )
        # El mensaje del estudiante se ve en el panel, no en el aviso.
    else:
        slot = data.slot.astimezone(UTC)
        if interview.status == "confirmed":
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Ya elegiste un horario.")
        if slot not in [datetime.fromisoformat(s) for s in interview.slots]:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "La empresa cambió los horarios. Actualiza y elige de nuevo.",
            )
        if slot <= datetime.now(UTC):
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, "Ese horario ya pasó. Elige otro."
            )
        if await _is_busy(session, application, slot, interview.duration_minutes):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Alguien más tomó ese horario. Elige otro.",
            )
        interview.status = "confirmed"
        interview.starts_at = slot
        interview.reminded = 0
        text = "{name} confirmó su entrevista para «{title}»: " + _when(slot) + "."

    await _notify(session, application, current_user, text)
    await session.commit()
    return await _get_application_with_relations(session, application_id)


@router.delete(
    "/{application_id}/interview",
    response_model=ApplicationResponse,
    summary="Cancelar la entrevista (empresa)",
)
async def cancel(
    application_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ApplicationResponse:
    application, interview = await _load(
        session, application_id, current_user, "company_id"
    )
    if interview is None or interview.status not in ("proposed", "confirmed"):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "No hay una entrevista que cancelar."
        )
    interview.status = "cancelled"
    interview.starts_at = None
    await _notify(
        session,
        application,
        current_user,
        "{name} canceló la entrevista para «{title}».",
    )
    await session.commit()
    return await _get_application_with_relations(session, application_id)
