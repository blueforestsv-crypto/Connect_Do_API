"""La del día (una pregunta diaria con rachas) y el ranking semanal de
universidades."""

import uuid
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, time, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.dependencies import get_current_user
from app.core.daily_questions import question_for
from app.db.session import get_db_session
from app.models.application import Application
from app.models.challenge import ChallengeSubmission
from app.models.daily import DailyAnswer, DailyStreak
from app.models.profile import Profile
from app.models.publication import Publication
from app.models.publication_interaction import PublicationComment
from app.models.user import User
from app.services.people_service import is_company
from app.services.publication_service import get_accepted_contact_ids

router = APIRouter(tags=["Daily"])

# El Salvador no tiene horario de verano.
SV = timezone(timedelta(hours=-6))
# Respuestas que se guardan: la semana del ranking y un poco más.
KEEP_DAYS = 8
POINTS = {
    "challenge": 10,
    "application": 5,
    "publication": 3,
    "comment": 1,
    "daily": 1,
}


def today() -> date:
    return datetime.now(SV).date()


def _week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


# =====================================================
# ESQUEMAS
# =====================================================
class Friend(BaseModel):
    id: uuid.UUID
    name: str
    photo: str | None = None
    option: int


class Streak(BaseModel):
    current: int
    best: int
    # Si hoy no responde, mañana vuelve a cero.
    at_risk: bool


class DailyOut(BaseModel):
    day: date
    question: str
    options: list[str]
    my_answer: int | None
    # Solo después de responder.
    results: list[int] | None
    total: int | None
    friends: list[Friend]
    streak: Streak


class AnswerIn(BaseModel):
    option: int = Field(ge=0, le=9)


class RankingEntry(BaseModel):
    rank: int
    university: str
    points: int
    students: int


class MyRanking(RankingEntry):
    my_points: int


class RankingOut(BaseModel):
    week_start: date
    entries: list[RankingEntry]
    mine: MyRanking | None
    points: dict[str, int]


# =====================================================
# LA DEL DÍA
# =====================================================
def _streak_out(streak: DailyStreak | None, day: date) -> Streak:
    if streak is None:
        return Streak(current=0, best=0, at_risk=False)
    alive = streak.last_day >= day - timedelta(days=1)
    return Streak(
        current=streak.current if alive else 0,
        best=streak.best,
        at_risk=alive and streak.last_day < day and streak.current > 0,
    )


async def _daily(session: AsyncSession, user: User) -> DailyOut:
    day = today()
    question, options = question_for(day)
    mine = (
        await session.execute(
            select(DailyAnswer.option).where(
                DailyAnswer.user_id == user.id, DailyAnswer.day == day
            )
        )
    ).scalar_one_or_none()
    streak = await session.get(DailyStreak, user.id, populate_existing=True)

    results = total = None
    friends: list[Friend] = []
    if mine is not None:
        counts = dict(
            (
                await session.execute(
                    select(DailyAnswer.option, func.count())
                    .where(DailyAnswer.day == day)
                    .group_by(DailyAnswer.option)
                )
            ).all()
        )
        results = [int(counts.get(i, 0)) for i in range(len(options))]
        total = sum(results)
        contacts = await get_accepted_contact_ids(session, user.id)
        if contacts:
            rows = (
                await session.execute(
                    select(DailyAnswer.option, User)
                    .join(User, User.id == DailyAnswer.user_id)
                    .options(selectinload(User.profile))
                    .where(
                        DailyAnswer.day == day,
                        DailyAnswer.user_id.in_(contacts),
                        User.is_active.is_(True),
                    )
                    .limit(8)
                )
            ).all()
            friends = [
                Friend(
                    id=friend.id,
                    name=f"{friend.first_name} {friend.last_name}".strip(),
                    photo=(
                        friend.profile.profile_image_base64 or friend.profile.avatar_url
                    )
                    if friend.profile
                    else None,
                    option=option,
                )
                for option, friend in rows
            ]
    return DailyOut(
        day=day,
        question=question,
        options=options,
        my_answer=mine,
        results=results,
        total=total,
        friends=friends,
        streak=_streak_out(streak, day),
    )


def _students_only(user: User) -> None:
    if is_company(user):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "La del día es para estudiantes."
        )


@router.get("/daily", response_model=DailyOut, summary="La pregunta de hoy")
async def get_daily(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> DailyOut:
    _students_only(current_user)
    return await _daily(session, current_user)


@router.post("/daily/answer", response_model=DailyOut, summary="Responder la de hoy")
async def answer_daily(
    data: AnswerIn,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> DailyOut:
    _students_only(current_user)
    day = today()
    _, options = question_for(day)
    if data.option >= len(options):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Esa opción no existe.")

    inserted = await session.execute(
        insert(DailyAnswer)
        .values(user_id=current_user.id, day=day, option=data.option)
        .on_conflict_do_nothing()
        .returning(DailyAnswer.user_id)
    )
    if inserted.first() is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Ya respondiste la de hoy.")

    streak = await session.get(DailyStreak, current_user.id)
    if streak is None:
        session.add(
            DailyStreak(user_id=current_user.id, current=1, best=1, last_day=day)
        )
    elif streak.last_day < day:
        streak.current = (
            streak.current + 1 if streak.last_day == day - timedelta(days=1) else 1
        )
        streak.best = max(streak.best, streak.current)
        streak.last_day = day
    await session.commit()
    return await _daily(session, current_user)


async def delete_old_answers(session: AsyncSession) -> None:
    """Mantenimiento: las respuestas viejas ya no sirven (la racha queda)."""
    await session.execute(
        delete(DailyAnswer).where(DailyAnswer.day < today() - timedelta(days=KEEP_DAYS))
    )
    await session.commit()


# =====================================================
# RANKING DE UNIVERSIDADES (SEMANAL)
# =====================================================
@router.get(
    "/rankings/universities",
    response_model=RankingOut,
    summary="Universidades con más actividad esta semana",
)
async def university_ranking(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> RankingOut:
    week = _week_start(today())
    since = datetime.combine(week, time(), tzinfo=SV).astimezone(UTC)
    key = func.lower(func.trim(Profile.university))

    async def collect(
        user_col, condition, kind: str
    ) -> list[tuple[str, uuid.UUID, int]]:
        rows = await session.execute(
            select(key, user_col, func.count())
            .select_from(user_col.class_)
            .join(Profile, Profile.user_id == user_col)
            .join(User, User.id == user_col)
            .where(
                condition,
                User.is_active.is_(True),
                User.account_type != "company",
                Profile.university.is_not(None),
                func.trim(Profile.university) != "",
            )
            .group_by(key, user_col)
        )
        return [(k, uid, count * POINTS[kind]) for k, uid, count in rows.all()]

    sources = [
        (Publication.author_id, Publication.created_at >= since, "publication"),
        (
            PublicationComment.author_id,
            PublicationComment.created_at >= since,
            "comment",
        ),
        (Application.student_id, Application.created_at >= since, "application"),
        (
            ChallengeSubmission.student_id,
            ChallengeSubmission.created_at >= since,
            "challenge",
        ),
        (DailyAnswer.user_id, DailyAnswer.day >= week, "daily"),
    ]
    points: Counter[str] = Counter()
    members: defaultdict[str, set[uuid.UUID]] = defaultdict(set)
    my_points = 0
    for user_col, condition, kind in sources:
        for k, uid, value in await collect(user_col, condition, kind):
            points[k] += value
            members[k].add(uid)
            if uid == current_user.id:
                my_points += value

    # El nombre que más se usa para cada universidad.
    spellings = (
        await session.execute(
            select(func.trim(Profile.university), func.count())
            .where(key.in_(list(points)) if points else False)
            .group_by(func.trim(Profile.university))
            .order_by(func.count().desc())
        )
    ).all()
    names: dict[str, str] = {}
    for name, _ in spellings:
        names.setdefault(name.lower(), name)

    ordered = sorted(points, key=lambda k: (-points[k], names.get(k, k)))
    entries = [
        RankingEntry(
            rank=index + 1,
            university=names.get(k, k),
            points=points[k],
            students=len(members[k]),
        )
        for index, k in enumerate(ordered)
    ]

    mine = None
    profile = (
        await session.execute(select(Profile).where(Profile.user_id == current_user.id))
    ).scalar_one_or_none()
    my_key = (profile.university or "").strip().lower() if profile else ""
    if my_key:
        entry = next(
            (e for e, k in zip(entries, ordered, strict=True) if k == my_key), None
        )
        mine = MyRanking(
            **(
                entry.model_dump()
                if entry
                else {
                    "rank": len(entries) + 1,
                    "university": profile.university.strip(),
                    "points": 0,
                    "students": 0,
                }
            ),
            my_points=my_points,
        )

    return RankingOut(week_start=week, entries=entries[:10], mine=mine, points=POINTS)
