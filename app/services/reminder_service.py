"""Recordatorios de entrevistas: un día antes y una hora antes.

Se crean como notificaciones (eso ya manda el aviso al teléfono). El
servidor los revisa cada pocos minutos mientras está despierto.
"""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.application import Application
from app.models.interview import Interview
from app.models.notification import Notification
from app.models.publication import Publication

DAY_BEFORE = 1
HOUR_BEFORE = 2


def _when(moment: datetime, now: datetime, prefix_today: str = "hoy") -> str:
    """ "hoy a las 3:00 p. m.", "mañana a las …" o "el jueves 12/3 a las …"."""
    from app.api.routes.interviews import _LOCAL, _when as full

    local = moment.astimezone(_LOCAL)
    hour = local.hour % 12 or 12
    at = f"a las {hour}:{local.minute:02d} {'a. m.' if local.hour < 12 else 'p. m.'}"
    days = (local.date() - now.astimezone(_LOCAL).date()).days
    if days == 0:
        return f"{prefix_today} {at}"
    if days == 1:
        return f"mañana {at}"
    return f"el {full(moment)}"


async def send_interview_reminders(
    session: AsyncSession, now: datetime | None = None
) -> int:
    """Crea los recordatorios que tocan. Devuelve cuántas entrevistas avisó."""
    now = now or datetime.now(UTC)
    rows = (
        await session.execute(
            select(Interview, Application, Publication.title)
            .join(Application, Application.id == Interview.application_id)
            .join(Publication, Publication.id == Application.publication_id)
            .where(
                Interview.status == "confirmed",
                Interview.starts_at > now,
                Interview.starts_at <= now + timedelta(hours=24),
                Interview.reminded < HOUR_BEFORE,
            )
            .with_for_update(of=Interview, skip_locked=True)
        )
    ).all()

    sent = 0
    for interview, application, title in rows:
        left = interview.starts_at - now
        if left <= timedelta(minutes=70):
            stage = HOUR_BEFORE
            when = "muy pronto: " + _when(interview.starts_at, now)
        elif interview.reminded < DAY_BEFORE and left > timedelta(hours=2):
            stage, when = DAY_BEFORE, _when(interview.starts_at, now)
        else:
            continue
        for user_id, kind in (
            (application.student_id, "application_status"),
            (application.company_id, "application_new"),
        ):
            session.add(
                Notification(
                    user_id=user_id,
                    type=kind,
                    title="Recordatorio de entrevista",
                    message=f"Tu entrevista para «{title}» es {when}.",
                    related_publication_id=application.publication_id,
                    is_read=False,
                )
            )
        interview.reminded = stage
        sent += 1
    await session.commit()
    return sent
