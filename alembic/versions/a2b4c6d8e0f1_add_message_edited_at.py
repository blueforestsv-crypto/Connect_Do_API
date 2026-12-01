"""add edited_at to messages and group messages

Revision ID: a2b4c6d8e0f1
Revises: f6d3a9b2c4e1
Create Date: 2026-11-30

"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "a2b4c6d8e0f1"
down_revision = "f6d3a9b2c4e1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("messages", "group_messages"):
        op.add_column(
            table, sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True)
        )


def downgrade() -> None:
    for table in ("group_messages", "messages"):
        op.drop_column(table, "edited_at")
