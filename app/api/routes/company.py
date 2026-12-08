"""Herramientas para cuentas de empresa: panel y búsqueda de talento.
Las usa sobre todo Connect It (el panel web de empresas)."""

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.dependencies import get_current_user
from app.api.routes.professional import JOB_TYPES
from app.db.session import get_db_session
from app.models.application import Application
from app.models.professional import ProfileView
from app.models.profile import Profile
from app.models.publication import Publication
from app.models.user import User
from app.services.offer_service import overdue_count
from app.services.safety_service import blocked_ids_query

router = APIRouter(prefix="/company", tags=["Company"])

STATUSES = ("new", "reviewed", "contacted", "interview", "selected", "rejected")


async def require_company(current_user: User = Depends(get_current_user)) -> User:
    if current_user.account_type != "company":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo para cuentas de empresa.")
    return current_user


# =====================================================
# PANEL
# =====================================================
class OfferSummary(BaseModel):
    id: uuid.UUID
    title: str
    type: str
    modality: str | None = None
    location: str | None = None
    created_at: datetime
    is_closed: bool
    applicants: int = 0
    new_applicants: int = 0


class RecentApplication(BaseModel):
    id: uuid.UUID
    student_id: uuid.UUID
    student_name: str
    publication_id: uuid.UUID
    publication_title: str
    status: str
    created_at: datetime


class DashboardTotals(BaseModel):
    open_offers: int = 0
    closed_offers: int = 0
    applicants: int = 0
    new_last_7_days: int = 0
    profile_views_7_days: int = 0
    # Sin responder y con el plazo vencido.
    overdue: int = 0
    # Retos con el plazo terminado que esperan ganadores.
    challenges_to_judge: int = 0
    by_status: dict[str, int] = {}


class CompanyDashboard(BaseModel):
    company_name: str
    company_verified: bool
    totals: DashboardTotals
    offers: list[OfferSummary]
    recent: list[RecentApplication]


@router.get("/dashboard", response_model=CompanyDashboard)
async def company_dashboard(
    company: User = Depends(require_company),
    session: AsyncSession = Depends(get_db_session),
) -> CompanyDashboard:
    week_ago = datetime.now(UTC) - timedelta(days=7)

    offers = (
        (
            await session.execute(
                select(Publication)
                .where(
                    Publication.author_id == company.id,
                    Publication.type.in_(JOB_TYPES),
                    Publication.is_active.is_(True),
                )
                .order_by(Publication.created_at.desc())
            )
        )
        .scalars()
        .all()
    )

    per_offer = {
        row.publication_id: (row.total, row.new)
        for row in (
            await session.execute(
                select(
                    Application.publication_id,
                    func.count().label("total"),
                    func.count().filter(Application.status == "new").label("new"),
                )
                .where(Application.company_id == company.id)
                .group_by(Application.publication_id)
            )
        ).all()
    }
    by_status = {s: 0 for s in STATUSES}
    for status_name, count in (
        await session.execute(
            select(Application.status, func.count())
            .where(Application.company_id == company.id)
            .group_by(Application.status)
        )
    ).all():
        by_status[status_name] = count

    new_week = (
        await session.execute(
            select(func.count()).where(
                Application.company_id == company.id,
                Application.created_at >= week_ago,
            )
        )
    ).scalar_one()
    views_week = (
        await session.execute(
            select(func.count()).where(
                ProfileView.viewed_id == company.id,
                ProfileView.viewed_at >= week_ago,
            )
        )
    ).scalar_one()

    recent_rows = (
        (
            await session.execute(
                select(Application)
                .options(
                    selectinload(Application.student),
                    selectinload(Application.publication),
                )
                .where(Application.company_id == company.id)
                .order_by(Application.created_at.desc())
                .limit(8)
            )
        )
        .scalars()
        .all()
    )

    await session.refresh(company, ["profile"])
    name = (
        company.profile.company_name if company.profile else None
    ) or f"{company.first_name} {company.last_name}".strip()

    return CompanyDashboard(
        company_name=name,
        company_verified=company.company_verified,
        totals=DashboardTotals(
            open_offers=sum(1 for o in offers if o.closed_at is None),
            closed_offers=sum(1 for o in offers if o.closed_at is not None),
            applicants=sum(by_status.values()),
            new_last_7_days=new_week,
            profile_views_7_days=views_week,
            overdue=await overdue_count(session, company.id),
            challenges_to_judge=(
                await session.execute(
                    select(func.count()).where(
                        Publication.author_id == company.id,
                        Publication.type == "challenge",
                        Publication.is_active.is_(True),
                        Publication.closed_at.is_(None),
                        Publication.deadline_at < datetime.now(UTC),
                    )
                )
            ).scalar_one(),
            by_status=by_status,
        ),
        offers=[
            OfferSummary(
                id=o.id,
                title=o.title,
                type=o.type,
                modality=o.modality,
                location=o.location,
                created_at=o.created_at,
                is_closed=o.closed_at is not None,
                applicants=per_offer.get(o.id, (0, 0))[0],
                new_applicants=per_offer.get(o.id, (0, 0))[1],
            )
            for o in offers
        ],
        recent=[
            RecentApplication(
                id=a.id,
                student_id=a.student_id,
                student_name=(
                    f"{a.student.first_name} {a.student.last_name}".strip()
                    if a.student
                    else "Usuario"
                ),
                publication_id=a.publication_id,
                publication_title=a.publication.title if a.publication else "",
                status=a.status,
                created_at=a.created_at,
            )
            for a in recent_rows
        ],
    )


# =====================================================
# BÚSQUEDA DE TALENTO
# =====================================================
class TalentCard(BaseModel):
    id: uuid.UUID
    name: str
    headline: str | None = None
    career: str | None = None
    university: str | None = None
    academic_level: str | None = None
    skills: list[str] = []
    photo: str | None = None
    has_applied: bool = False


@router.get("/talent", response_model=list[TalentCard])
async def search_talent(
    q: str | None = Query(default=None, max_length=100),
    career: str | None = Query(default=None, max_length=200),
    university: str | None = Query(default=None, max_length=200),
    skill: str | None = Query(default=None, max_length=50),
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    company: User = Depends(require_company),
    session: AsyncSession = Depends(get_db_session),
) -> list[TalentCard]:
    """Estudiantes con perfil público (los privados no aparecen)."""
    query = (
        select(User, Profile)
        .join(Profile, Profile.user_id == User.id)
        .where(
            User.account_type == "student",
            User.is_active.is_(True),
            User.id != company.id,
            User.id.not_in(blocked_ids_query(company.id)),
            Profile.is_private.is_(False),
        )
        .order_by(Profile.updated_at.desc())
        .limit(limit)
        .offset(offset)
    )
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        query = query.where(
            or_(
                func.concat(User.first_name, " ", User.last_name).ilike(pattern),
                Profile.headline.ilike(pattern),
                Profile.career.ilike(pattern),
                cast(Profile.skills, String).ilike(pattern),
            )
        )
    if career and career.strip():
        query = query.where(Profile.career.ilike(f"%{career.strip()}%"))
    if university and university.strip():
        query = query.where(Profile.university.ilike(f"%{university.strip()}%"))
    if skill and skill.strip():
        query = query.where(cast(Profile.skills, String).ilike(f"%{skill.strip()}%"))

    rows = (await session.execute(query)).all()
    applied = set(
        (
            await session.execute(
                select(Application.student_id).where(
                    Application.company_id == company.id,
                    Application.student_id.in_([u.id for u, _ in rows]),
                )
            )
        ).scalars()
    )
    return [
        TalentCard(
            id=user.id,
            name=f"{user.first_name} {user.last_name}".strip(),
            headline=profile.headline,
            career=profile.career,
            university=profile.university,
            academic_level=profile.academic_level,
            skills=profile.skills or [],
            photo=profile.profile_image_base64 or profile.avatar_url,
            has_applied=user.id in applied,
        )
        for user, profile in rows
    ]
