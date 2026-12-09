"""Compartir publicaciones en el inicio propio

Revision ID: e2f4a6b8c0d3
Revises: d1e3f5a7b9c2
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e2f4a6b8c0d3"
down_revision: str | None = "d1e3f5a7b9c2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "publications",
        sa.Column("shared_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "publications_shared_id_fkey",
        "publications",
        "publications",
        ["shared_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index("ix_publications_shared_id", "publications", ["shared_id"])


def downgrade() -> None:
    op.drop_column("publications", "shared_id")
