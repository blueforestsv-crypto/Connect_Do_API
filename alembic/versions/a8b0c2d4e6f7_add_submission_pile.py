"""Clasificar los trabajos de un reto

Revision ID: a8b0c2d4e6f7
Revises: f7a9b1c3d5e6
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a8b0c2d4e6f7"
down_revision: str | None = "f7a9b1c3d5e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "challenge_submissions", sa.Column("pile", sa.String(10), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("challenge_submissions", "pile")
