"""add closed offers and company website/location

Revision ID: b3c5d7e9f1a2
Revises: a2b4c6d8e0f1
Create Date: 2026-11-30

"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "b3c5d7e9f1a2"
down_revision = "a2b4c6d8e0f1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Oferta cerrada: sigue visible, pero ya no recibe postulaciones.
    op.add_column(
        "publications",
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "profiles", sa.Column("company_website", sa.String(length=300), nullable=True)
    )
    op.add_column(
        "profiles", sa.Column("company_location", sa.String(length=120), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("profiles", "company_location")
    op.drop_column("profiles", "company_website")
    op.drop_column("publications", "closed_at")
