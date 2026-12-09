"""Campañas de anuncios (campaña, conjunto, anuncio y métricas por día)

Revision ID: f3a5b7c9d1e4
Revises: e2f4a6b8c0d3
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f3a5b7c9d1e4"
down_revision: str | None = "e2f4a6b8c0d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "campaigns",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "company_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("objective", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("review_note", sa.String(300), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "objective IN ('reach', 'applications', 'followers')",
            name="ck_campaigns_objective",
        ),
        sa.CheckConstraint(
            "status IN ('in_review', 'active', 'paused', 'rejected', 'ended')",
            name="ck_campaigns_status",
        ),
    )
    op.create_index("ix_campaigns_company_id", "campaigns", ["company_id"])
    op.create_index("ix_campaigns_status", "campaigns", ["status"])

    op.create_table(
        "ad_sets",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "campaign_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("campaigns.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("budget_type", sa.String(10), nullable=False),
        sa.Column("budget_cents", sa.Integer(), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "universities",
            postgresql.ARRAY(sa.String(150)),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "careers",
            postgresql.ARRAY(sa.String(150)),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "academic_levels",
            postgresql.ARRAY(sa.String(100)),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "placements",
            postgresql.ARRAY(sa.String(10)),
            server_default="{feed}",
            nullable=False,
        ),
        sa.CheckConstraint(
            "budget_type IN ('daily', 'total')", name="ck_ad_sets_budget_type"
        ),
        sa.CheckConstraint("budget_cents > 0", name="ck_ad_sets_budget_positive"),
    )

    op.create_table(
        "ads",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "ad_set_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("ad_sets.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column(
            "publication_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("publications.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    op.create_index("ix_ads_publication_id", "ads", ["publication_id"])

    op.create_table(
        "ad_daily_stats",
        sa.Column(
            "ad_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("ads.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("impressions", sa.Integer(), nullable=False),
        sa.Column("clicks", sa.Integer(), nullable=False),
        sa.Column("spend_millicents", sa.BigInteger(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("ad_daily_stats")
    op.drop_index("ix_ads_publication_id", table_name="ads")
    op.drop_table("ads")
    op.drop_table("ad_sets")
    op.drop_index("ix_campaigns_status", table_name="campaigns")
    op.drop_index("ix_campaigns_company_id", table_name="campaigns")
    op.drop_table("campaigns")
