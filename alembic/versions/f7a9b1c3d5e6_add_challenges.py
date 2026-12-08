"""Retos de empresas

Revision ID: f7a9b1c3d5e6
Revises: e6f8a0b2c4d5
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f7a9b1c3d5e6"
down_revision: str | None = "e6f8a0b2c4d5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TYPES = "'general', 'internship', 'job', 'social_service', 'freelance', 'announcement'"


def _set_types(types: str) -> None:
    op.drop_constraint("ck_publications_type", "publications", type_="check")
    op.create_check_constraint(
        "ck_publications_type", "publications", f"type IN ({types})"
    )


def _id(name: str, target: str, ondelete: str, nullable: bool = False) -> sa.Column:
    return sa.Column(
        name,
        postgresql.UUID(as_uuid=True),
        sa.ForeignKey(target, ondelete=ondelete),
        nullable=nullable,
    )


def _now(name: str) -> sa.Column:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def upgrade() -> None:
    _set_types(f"{_TYPES}, 'challenge'")
    op.add_column(
        "publications",
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("publications", sa.Column("prize", sa.String(120), nullable=True))

    op.create_table(
        "challenge_submissions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        _id("publication_id", "publications.id", "CASCADE"),
        _id("student_id", "users.id", "CASCADE"),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("link", sa.String(500), nullable=True),
        sa.Column("media_items", postgresql.JSONB(), nullable=True),
        sa.Column("is_winner", sa.Boolean(), server_default="false", nullable=False),
        _now("created_at"),
        _now("updated_at"),
        sa.UniqueConstraint(
            "publication_id", "student_id", name="uq_challenge_submission_student"
        ),
    )
    op.create_index(
        "ix_challenge_submissions_student_id", "challenge_submissions", ["student_id"]
    )

    op.create_table(
        "challenge_badges",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        _id("user_id", "users.id", "CASCADE"),
        _id("publication_id", "publications.id", "SET NULL", nullable=True),
        sa.Column("challenge_title", sa.String(160), nullable=False),
        sa.Column("company_name", sa.String(200), nullable=False),
        _now("created_at"),
        sa.UniqueConstraint(
            "user_id", "publication_id", name="uq_challenge_badge_user_publication"
        ),
    )
    op.create_index("ix_challenge_badges_user_id", "challenge_badges", ["user_id"])


def downgrade() -> None:
    op.drop_table("challenge_badges")
    op.drop_table("challenge_submissions")
    op.drop_column("publications", "prize")
    op.drop_column("publications", "deadline_at")
    # Los retos pasan a ser convocatorias (no se pierde lo publicado).
    op.execute("UPDATE publications SET type = 'announcement' WHERE type = 'challenge'")
    _set_types(_TYPES)
