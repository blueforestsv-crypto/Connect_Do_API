"""La del día (respuestas y rachas) y recordatorios de entrevistas

Revision ID: c7e9a1b3d5f8
Revises: f3a5b7c9d1e4
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c7e9a1b3d5f8"
down_revision: str | None = "f3a5b7c9d1e4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "daily_answers",
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("option", sa.SmallInteger(), nullable=False),
    )
    op.create_index("ix_daily_answers_day", "daily_answers", ["day"])
    op.create_table(
        "daily_streaks",
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("current", sa.Integer(), nullable=False),
        sa.Column("best", sa.Integer(), nullable=False),
        sa.Column("last_day", sa.Date(), nullable=False),
    )
    op.add_column(
        "interviews",
        sa.Column("reminded", sa.SmallInteger(), server_default="0", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("interviews", "reminded")
    op.drop_table("daily_streaks")
    op.drop_index("ix_daily_answers_day", table_name="daily_answers")
    op.drop_table("daily_answers")
