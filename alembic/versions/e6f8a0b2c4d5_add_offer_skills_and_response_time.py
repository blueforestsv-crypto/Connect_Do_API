"""Habilidades que pide una oferta y plazo de respuesta

Revision ID: e6f8a0b2c4d5
Revises: d5e7f9a1b3c4
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e6f8a0b2c4d5"
down_revision: str | None = "d5e7f9a1b3c4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "publications", sa.Column("skills", postgresql.JSONB(), nullable=True)
    )
    op.add_column(
        "publications", sa.Column("response_days", sa.SmallInteger(), nullable=True)
    )
    for column in ("respond_by", "responded_at"):
        op.add_column(
            "applications",
            sa.Column(column, sa.DateTime(timezone=True), nullable=True),
        )


def downgrade() -> None:
    for column in ("responded_at", "respond_by"):
        op.drop_column("applications", column)
    op.drop_column("publications", "response_days")
    op.drop_column("publications", "skills")
