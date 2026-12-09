"""Campañas de anuncios (como en Meta) y su entrega en la app.

Fase de prueba: hay presupuesto, precio por mil vistas y gasto, pero no se
cobra nada todavía.
"""

import random
import uuid
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.dependencies import get_current_user
from app.api.routes.safety import require_admin
from app.core.config import settings
from app.core.rate_limit import rate_limit
from app.db.session import get_db_session
from app.models.ads import Ad, AdDailyStat, AdSet, Campaign
from app.models.application import Application
from app.models.notification import Notification
from app.models.profile import Profile
from app.models.publication import Publication
from app.models.social import Follow
from app.models.user import User
from app.schemas.publication import PublicationResponse
from app.services.people_service import is_company
from app.services.publication_interaction_service import build_publication_responses
from app.services.safety_service import blocked_ids

router = APIRouter(tags=["Ads"])

# El Salvador no tiene horario de verano.
SV = timezone(timedelta(hours=-6))
OPPORTUNITY_TYPES = ("job", "internship", "social_service", "freelance")
MAX_DAYS = 90
CTA = {"reach": "Ver más", "applications": "Postularme", "followers": "Ver perfil"}

Objective = Literal["reach", "applications", "followers"]
Placement = Literal["feed", "jobs"]


def _cpm() -> int:
    return settings.ads_cpm_cents


def _today() -> date:
    return datetime.now(SV).date()


def _month_start() -> date:
    return _today().replace(day=1)


# =====================================================
# ESQUEMAS
# =====================================================
class Audience(BaseModel):
    universities: list[str] = Field(default=[], max_length=20)
    careers: list[str] = Field(default=[], max_length=20)
    academic_levels: list[str] = Field(default=[], max_length=10)

    @field_validator("universities", "careers", "academic_levels")
    @classmethod
    def _clean(cls, values: list[str]) -> list[str]:
        clean: list[str] = []
        for value in values:
            text = value.strip()[:150]
            if text and text.lower() not in {c.lower() for c in clean}:
                clean.append(text)
        return clean


class Budget(BaseModel):
    budget_type: Literal["daily", "total"] = "daily"
    # De $1 a $1,000.
    budget_cents: int = Field(ge=100, le=100_000)
    starts_at: datetime | None = None
    ends_at: datetime

    @model_validator(mode="after")
    def _dates(self) -> "Budget":
        now = datetime.now(UTC)
        starts = self.starts_at or now
        if starts.tzinfo is None or self.ends_at.tzinfo is None:
            raise ValueError("Las fechas deben llevar zona horaria.")
        if self.ends_at <= max(starts, now):
            raise ValueError("La fecha de fin debe ser después del inicio.")
        if self.ends_at - starts > timedelta(days=MAX_DAYS):
            raise ValueError(f"Una campaña dura como mucho {MAX_DAYS} días.")
        return self


class CampaignIn(Budget):
    name: str = Field(min_length=1, max_length=120)
    objective: Objective
    publication_id: uuid.UUID
    audience: Audience = Audience()
    placements: list[Placement] = Field(default=["feed"], min_length=1)

    @field_validator("name", mode="before")
    @classmethod
    def _strip(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("placements")
    @classmethod
    def _unique(cls, values: list[str]) -> list[str]:
        return sorted(set(values))


class CampaignPatch(BaseModel):
    """Pausar, reanudar o terminar; o cambiar presupuesto, fechas o público
    (eso vuelve a revisión)."""

    action: Literal["pause", "resume", "end"] | None = None
    name: str | None = Field(default=None, min_length=1, max_length=120)
    budget_type: Literal["daily", "total"] | None = None
    budget_cents: int | None = Field(default=None, ge=100, le=100_000)
    ends_at: datetime | None = None
    audience: Audience | None = None
    placements: list[Placement] | None = Field(default=None, min_length=1)


class DayStat(BaseModel):
    day: date
    impressions: int
    clicks: int
    spend_cents: float


class CampaignOut(BaseModel):
    id: uuid.UUID
    name: str
    objective: str
    # in_review | active | paused | rejected | ended
    status: str
    review_note: str | None
    created_at: datetime
    budget_type: str
    budget_cents: int
    starts_at: datetime
    ends_at: datetime
    audience: Audience
    placements: list[str]
    publication_id: uuid.UUID
    publication_title: str
    publication_type: str
    impressions: int = 0
    clicks: int = 0
    ctr: float = 0
    spend_cents: float = 0
    # Según el objetivo: vistas, postulaciones o seguidores nuevos.
    results: int = 0
    daily: list[DayStat] | None = None


class AdInfo(BaseModel):
    id: uuid.UUID
    campaign_id: uuid.UUID
    objective: str
    cta: str


class AudienceEstimate(BaseModel):
    people: int
    universities: list[str]
    careers: list[str]
    academic_levels: list[str]


class BillingCampaign(BaseModel):
    id: uuid.UUID
    name: str
    month_cents: float
    total_cents: float


class BillingOut(BaseModel):
    test_phase: bool = True
    note: str
    cpm_cents: int
    month_cents: float
    total_cents: float
    campaigns: list[BillingCampaign]


class ReviewIn(BaseModel):
    approved: bool
    reason: str | None = Field(default=None, max_length=300)


class PendingCampaign(BaseModel):
    campaign: CampaignOut
    company_id: uuid.UUID
    company_name: str
    publication_text: str


# =====================================================
# AYUDAS
# =====================================================
def _require_company(user: User) -> None:
    if not is_company(user):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Solo las empresas pueden crear anuncios."
        )


def _effective_status(campaign: Campaign) -> str:
    if campaign.status in ("active", "paused") and campaign.ad_set.ends_at <= (
        datetime.now(UTC)
    ):
        return "ended"
    return campaign.status


async def _publication_for_ad(
    session: AsyncSession, company: User, publication_id: uuid.UUID, objective: str
) -> Publication:
    publication = await session.get(Publication, publication_id)
    if (
        publication is None
        or publication.author_id != company.id
        or not publication.is_active
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Publicación no encontrada.")
    if publication.visibility != "public":
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Solo se promocionan publicaciones públicas."
        )
    if publication.shared_id is not None:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "No se puede promocionar algo compartido."
        )
    if objective == "applications" and (
        publication.type not in OPPORTUNITY_TYPES or publication.closed_at is not None
    ):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Para conseguir postulaciones, elige una oferta abierta.",
        )
    return publication


async def _stats(
    session: AsyncSession, ad_ids: list[uuid.UUID], since: date | None = None
) -> dict[uuid.UUID, tuple[int, int, int]]:
    """(vistas, clics, gasto en milésimas de centavo) por anuncio."""
    if not ad_ids:
        return {}
    query = (
        select(
            AdDailyStat.ad_id,
            func.sum(AdDailyStat.impressions),
            func.sum(AdDailyStat.clicks),
            func.sum(AdDailyStat.spend_millicents),
        )
        .where(AdDailyStat.ad_id.in_(ad_ids))
        .group_by(AdDailyStat.ad_id)
    )
    if since is not None:
        query = query.where(AdDailyStat.day >= since)
    return {
        ad_id: (int(views or 0), int(clicks or 0), int(spend or 0))
        for ad_id, views, clicks, spend in (await session.execute(query)).all()
    }


async def _results(session: AsyncSession, campaign: Campaign, views: int) -> int:
    ad_set = campaign.ad_set
    until = min(ad_set.ends_at, datetime.now(UTC))
    if campaign.objective == "applications":
        query = select(func.count()).where(
            Application.publication_id == ad_set.ad.publication_id,
            Application.created_at >= ad_set.starts_at,
            Application.created_at <= until,
        )
    elif campaign.objective == "followers":
        query = select(func.count()).where(
            Follow.followed_id == campaign.company_id,
            Follow.created_at >= ad_set.starts_at,
            Follow.created_at <= until,
        )
    else:
        return views
    return int((await session.execute(query)).scalar_one())


async def _out(
    session: AsyncSession, campaign: Campaign, *, daily: bool = False
) -> CampaignOut:
    ad_set = campaign.ad_set
    ad = ad_set.ad
    publication = await session.get(Publication, ad.publication_id)
    views, clicks, spend = (await _stats(session, [ad.id])).get(ad.id, (0, 0, 0))
    days = None
    if daily:
        rows = (
            await session.execute(
                select(AdDailyStat)
                .where(AdDailyStat.ad_id == ad.id)
                .order_by(AdDailyStat.day)
            )
        ).scalars()
        days = [
            DayStat(
                day=row.day,
                impressions=row.impressions,
                clicks=row.clicks,
                spend_cents=row.spend_millicents / 1000,
            )
            for row in rows
        ]
    return CampaignOut(
        id=campaign.id,
        name=campaign.name,
        objective=campaign.objective,
        status=_effective_status(campaign),
        review_note=campaign.review_note,
        created_at=campaign.created_at,
        budget_type=ad_set.budget_type,
        budget_cents=ad_set.budget_cents,
        starts_at=ad_set.starts_at,
        ends_at=ad_set.ends_at,
        audience=Audience(
            universities=ad_set.universities,
            careers=ad_set.careers,
            academic_levels=ad_set.academic_levels,
        ),
        placements=ad_set.placements,
        publication_id=ad.publication_id,
        publication_title=(publication.title if publication else "")
        or (publication.description[:80] if publication else ""),
        publication_type=publication.type if publication else "general",
        impressions=views,
        clicks=clicks,
        ctr=round(clicks / views * 100, 2) if views else 0,
        spend_cents=spend / 1000,
        results=await _results(session, campaign, views),
        daily=days,
    )


async def _reload(session: AsyncSession, campaign_id: uuid.UUID) -> Campaign:
    """La campaña con su conjunto y su anuncio, recién leídos."""
    return (
        await session.execute(
            select(Campaign)
            .where(Campaign.id == campaign_id)
            .options(selectinload(Campaign.ad_set).selectinload(AdSet.ad))
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


async def _own_campaign(
    session: AsyncSession, company: User, campaign_id: uuid.UUID
) -> Campaign:
    campaign = await session.get(Campaign, campaign_id)
    if campaign is None or campaign.company_id != company.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Campaña no encontrada.")
    return campaign


def _lower(values: list[str]) -> set[str]:
    return {value.strip().lower() for value in values}


def _matches(ad_set: AdSet, profile: Profile | None) -> bool:
    for wanted, value in (
        (ad_set.universities, profile.university if profile else None),
        (ad_set.careers, profile.career if profile else None),
        (ad_set.academic_levels, profile.academic_level if profile else None),
    ):
        if wanted and (value or "").strip().lower() not in _lower(wanted):
            return False
    return True


# =====================================================
# CAMPAÑAS DE LA EMPRESA
# =====================================================
@router.post(
    "/ads/campaigns",
    response_model=CampaignOut,
    status_code=status.HTTP_201_CREATED,
    summary="Crear una campaña (campaña, conjunto y anuncio)",
    dependencies=[Depends(rate_limit("ads_create", 20, 3600))],
)
async def create_campaign(
    data: CampaignIn,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> CampaignOut:
    _require_company(current_user)
    await _publication_for_ad(
        session, current_user, data.publication_id, data.objective
    )
    if "jobs" in data.placements and data.objective != "applications":
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "En Empleos solo se anuncian ofertas (objetivo Postulaciones).",
        )

    campaign = Campaign(
        company_id=current_user.id,
        name=data.name,
        objective=data.objective,
        status="in_review",
    )
    ad_set = AdSet(
        budget_type=data.budget_type,
        budget_cents=data.budget_cents,
        starts_at=data.starts_at or datetime.now(UTC),
        ends_at=data.ends_at,
        universities=data.audience.universities,
        careers=data.audience.careers,
        academic_levels=data.audience.academic_levels,
        placements=data.placements,
    )
    ad_set.ad = Ad(publication_id=data.publication_id)
    campaign.ad_set = ad_set
    session.add(campaign)
    await session.commit()
    return await _out(session, await _reload(session, campaign.id))


@router.get("/ads/campaigns", response_model=list[CampaignOut], summary="Mis campañas")
async def list_campaigns(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[CampaignOut]:
    _require_company(current_user)
    campaigns = (
        await session.execute(
            select(Campaign)
            .where(Campaign.company_id == current_user.id)
            .order_by(Campaign.created_at.desc())
        )
    ).scalars()
    return [await _out(session, campaign) for campaign in campaigns]


@router.get(
    "/ads/campaigns/{campaign_id}",
    response_model=CampaignOut,
    summary="Detalle de una campaña, día por día",
)
async def get_campaign(
    campaign_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> CampaignOut:
    _require_company(current_user)
    campaign = await _own_campaign(session, current_user, campaign_id)
    return await _out(session, campaign, daily=True)


@router.patch(
    "/ads/campaigns/{campaign_id}",
    response_model=CampaignOut,
    summary="Pausar, reanudar, terminar o editar una campaña",
)
async def update_campaign(
    campaign_id: uuid.UUID,
    data: CampaignPatch,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> CampaignOut:
    _require_company(current_user)
    campaign = await _own_campaign(session, current_user, campaign_id)
    current = _effective_status(campaign)
    if current == "ended":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Esta campaña ya terminó.")
    ad_set = campaign.ad_set

    if data.action == "pause":
        if current != "active":
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, "Solo se pausa una campaña activa."
            )
        campaign.status = "paused"
    elif data.action == "resume":
        if current != "paused":
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, "Esta campaña no está pausada."
            )
        campaign.status = "active"
    elif data.action == "end":
        campaign.status = "ended"
        ad_set.ends_at = min(ad_set.ends_at, datetime.now(UTC))

    if data.name is not None:
        campaign.name = data.name.strip()

    changes_delivery = any(
        value is not None
        for value in (
            data.budget_type,
            data.budget_cents,
            data.ends_at,
            data.audience,
            data.placements,
        )
    )
    if changes_delivery:
        if data.action is not None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Haz un cambio a la vez.")
        budget = Budget(
            budget_type=data.budget_type or ad_set.budget_type,
            budget_cents=data.budget_cents or ad_set.budget_cents,
            starts_at=ad_set.starts_at,
            ends_at=data.ends_at or ad_set.ends_at,
        )
        placements = sorted(set(data.placements or ad_set.placements))
        if "jobs" in placements and campaign.objective != "applications":
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "En Empleos solo se anuncian ofertas (objetivo Postulaciones).",
            )
        ad_set.budget_type = budget.budget_type
        ad_set.budget_cents = budget.budget_cents
        ad_set.ends_at = budget.ends_at
        ad_set.placements = placements
        if data.audience is not None:
            ad_set.universities = data.audience.universities
            ad_set.careers = data.audience.careers
            ad_set.academic_levels = data.audience.academic_levels
        # Como en Meta: cada cambio en la entrega se vuelve a revisar.
        campaign.status = "in_review"
        campaign.review_note = None

    await session.commit()
    return await _out(session, await _reload(session, campaign.id))


@router.delete(
    "/ads/campaigns/{campaign_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Borrar una campaña que nunca se mostró",
)
async def delete_campaign(
    campaign_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    _require_company(current_user)
    campaign = await _own_campaign(session, current_user, campaign_id)
    ad_id = campaign.ad_set.ad.id
    if (await _stats(session, [ad_id])).get(ad_id, (0, 0, 0))[0] > 0:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Ya se mostró: termínala en lugar de borrarla, para conservar su "
            "facturación.",
        )
    await session.delete(campaign)
    await session.commit()


@router.get(
    "/ads/audience-estimate",
    response_model=AudienceEstimate,
    summary="Tamaño estimado del público y opciones para elegir",
)
async def audience_estimate(
    universities: list[str] = Query(default=[]),
    careers: list[str] = Query(default=[]),
    academic_levels: list[str] = Query(default=[]),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> AudienceEstimate:
    _require_company(current_user)
    audience = Audience(
        universities=universities,
        careers=careers,
        academic_levels=academic_levels,
    )
    students = (
        select(Profile)
        .join(User, User.id == Profile.user_id)
        .where(User.is_active.is_(True), User.account_type != "company")
    )
    for column, wanted in (
        (Profile.university, audience.universities),
        (Profile.career, audience.careers),
        (Profile.academic_level, audience.academic_levels),
    ):
        if wanted:
            students = students.where(
                func.lower(func.trim(column)).in_(sorted(_lower(wanted)))
            )
    count = select(func.count()).select_from(students.subquery())

    async def options(column) -> list[str]:
        clean = func.trim(column)
        rows = await session.execute(
            select(clean)
            .join(User, User.id == Profile.user_id)
            .where(
                User.is_active.is_(True),
                User.account_type != "company",
                column.is_not(None),
                clean != "",
            )
            .group_by(clean)
            .order_by(func.count().desc(), clean)
            .limit(60)
        )
        return [value for (value,) in rows.all()]

    return AudienceEstimate(
        people=int((await session.execute(count)).scalar_one()),
        universities=await options(Profile.university),
        careers=await options(Profile.career),
        academic_levels=await options(Profile.academic_level),
    )


@router.get("/ads/billing", response_model=BillingOut, summary="Facturación")
async def billing(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> BillingOut:
    _require_company(current_user)
    campaigns = list(
        (
            await session.execute(
                select(Campaign)
                .where(Campaign.company_id == current_user.id)
                .order_by(Campaign.created_at.desc())
            )
        ).scalars()
    )
    ad_ids = [campaign.ad_set.ad.id for campaign in campaigns]
    total = await _stats(session, ad_ids)
    month = await _stats(session, ad_ids, since=_month_start())
    rows = [
        BillingCampaign(
            id=campaign.id,
            name=campaign.name,
            month_cents=month.get(campaign.ad_set.ad.id, (0, 0, 0))[2] / 1000,
            total_cents=total.get(campaign.ad_set.ad.id, (0, 0, 0))[2] / 1000,
        )
        for campaign in campaigns
    ]
    return BillingOut(
        note=(
            "Durante la fase de prueba los anuncios son gratis. Cuando empecemos "
            "a cobrar te avisaremos y podrás agregar un método de pago."
        ),
        cpm_cents=_cpm(),
        month_cents=sum(row.month_cents for row in rows),
        total_cents=sum(row.total_cents for row in rows),
        campaigns=[row for row in rows if row.total_cents > 0],
    )


# =====================================================
# ENTREGA EN LA APP
# =====================================================
class ServedAd(PublicationResponse):
    ad: AdInfo


async def _record(
    session: AsyncSession, ad_id: uuid.UUID, *, views: int = 0, clicks: int = 0
) -> None:
    values = {
        "impressions": views,
        "clicks": clicks,
        "spend_millicents": views * _cpm(),
    }
    statement = insert(AdDailyStat).values(ad_id=ad_id, day=_today(), **values)
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=["ad_id", "day"],
            set_={
                name: getattr(AdDailyStat, name) + getattr(statement.excluded, name)
                for name in values
            },
        )
    )


@router.get(
    "/ads/serve",
    response_model=list[ServedAd],
    summary="Anuncios para mostrar (cada uno cuenta como una vista)",
)
async def serve_ads(
    placement: Placement = "feed",
    limit: int = Query(default=2, ge=1, le=5),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[ServedAd]:
    if is_company(current_user):
        return []
    now = datetime.now(UTC)
    blocked = await blocked_ids(session, current_user.id)
    rows = (
        await session.execute(
            select(Campaign, Publication)
            .join(AdSet, AdSet.campaign_id == Campaign.id)
            .join(Ad, Ad.ad_set_id == AdSet.id)
            .join(Publication, Publication.id == Ad.publication_id)
            .join(User, User.id == Campaign.company_id)
            .options(selectinload(Publication.author).selectinload(User.profile))
            .where(
                Campaign.status == "active",
                AdSet.starts_at <= now,
                AdSet.ends_at > now,
                AdSet.placements.any(placement),
                Campaign.company_id != current_user.id,
                Campaign.company_id.not_in(blocked or [uuid.uuid4()]),
                User.is_active.is_(True),
                Publication.is_active.is_(True),
                Publication.visibility == "public",
                Publication.closed_at.is_(None),
            )
        )
    ).all()
    if not rows:
        return []

    profile = (
        await session.execute(select(Profile).where(Profile.user_id == current_user.id))
    ).scalar_one_or_none()
    candidates = [(c, p) for c, p in rows if _matches(c.ad_set, profile)]
    ad_ids = [c.ad_set.ad.id for c, _ in candidates]
    today = await _stats(session, ad_ids, since=_today())
    total = await _stats(session, ad_ids)

    weighted = []
    for campaign, publication in candidates:
        ad_set = campaign.ad_set
        budget = ad_set.budget_cents * 1000
        spent = (today if ad_set.budget_type == "daily" else total).get(
            ad_set.ad.id, (0, 0, 0)
        )[2]
        if spent + _cpm() > budget:
            continue
        # Más peso a la que va más atrasada en gastar su presupuesto.
        weighted.append((campaign, publication, 1 - spent / budget))

    chosen: list[tuple[Campaign, Publication]] = []
    while weighted and len(chosen) < limit:
        pick = random.choices(range(len(weighted)), [w for *_, w in weighted])[0]
        campaign, publication, _ = weighted.pop(pick)
        chosen.append((campaign, publication))

    for campaign, _ in chosen:
        await _record(session, campaign.ad_set.ad.id, views=1)
    await session.commit()

    responses = await build_publication_responses(
        session, [publication for _, publication in chosen], current_user.id
    )
    return [
        ServedAd(
            **response.model_dump(exclude={"is_closed"}),
            ad=AdInfo(
                id=campaign.ad_set.ad.id,
                campaign_id=campaign.id,
                objective=campaign.objective,
                cta=CTA[campaign.objective],
            ),
        )
        for response, (campaign, _) in zip(responses, chosen, strict=True)
    ]


@router.post(
    "/ads/{ad_id}/click",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Tocaron el botón del anuncio",
    dependencies=[Depends(rate_limit("ads_click", 120, 3600))],
)
async def click_ad(
    ad_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    company_id = (
        await session.execute(
            select(Campaign.company_id)
            .join(AdSet, AdSet.campaign_id == Campaign.id)
            .join(Ad, Ad.ad_set_id == AdSet.id)
            .where(Ad.id == ad_id)
        )
    ).scalar_one_or_none()
    if company_id is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Anuncio no encontrado.")
    # Los clics de la propia empresa no cuentan.
    if company_id != current_user.id:
        await _record(session, ad_id, clicks=1)
        await session.commit()


# =====================================================
# REVISIÓN (MODERADORES)
# =====================================================
@router.get(
    "/admin/ads/pending",
    response_model=list[PendingCampaign],
    summary="Anuncios por revisar",
)
async def pending_ads(
    _: User = Depends(require_admin),
    session: AsyncSession = Depends(get_db_session),
) -> list[PendingCampaign]:
    rows = (
        await session.execute(
            select(Campaign, User)
            .join(User, User.id == Campaign.company_id)
            .options(selectinload(User.profile))
            .where(Campaign.status == "in_review")
            .order_by(Campaign.updated_at)
        )
    ).all()
    result = []
    for campaign, company in rows:
        out = await _out(session, campaign)
        publication = await session.get(Publication, out.publication_id)
        name = (company.profile.company_name if company.profile else None) or (
            f"{company.first_name} {company.last_name}".strip()
        )
        result.append(
            PendingCampaign(
                campaign=out,
                company_id=company.id,
                company_name=name,
                publication_text=(
                    f"{publication.title}\n{publication.description}".strip()[:400]
                    if publication
                    else ""
                ),
            )
        )
    return result


@router.post(
    "/admin/ads/{campaign_id}/review",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Aprobar o rechazar una campaña",
)
async def review_ad(
    campaign_id: uuid.UUID,
    data: ReviewIn,
    _: User = Depends(require_admin),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    campaign = await session.get(Campaign, campaign_id)
    if campaign is None or campaign.status != "in_review":
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "No hay una campaña por revisar con ese id."
        )
    reason = (data.reason or "").strip() or None
    campaign.status = "active" if data.approved else "rejected"
    campaign.review_note = None if data.approved else reason
    session.add(
        Notification(
            user_id=campaign.company_id,
            type="ad_review",
            title="Tu anuncio",
            message=(
                f"¡Tu campaña «{campaign.name}» fue aprobada y ya se está mostrando!"
                if data.approved
                else f"Tu campaña «{campaign.name}» no fue aprobada"
                + (f": {reason}" if reason else ".")
            ),
            related_publication_id=campaign.ad_set.ad.publication_id,
            is_read=False,
        )
    )
    await session.commit()
