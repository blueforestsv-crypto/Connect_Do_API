"""Inicio de sesión con HUAWEI ID: users.huawei_sub

Revision ID: d5e7f9a1b3c4
Revises: c4d6e8f0a2b3
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d5e7f9a1b3c4"
down_revision: str | None = "c4d6e8f0a2b3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("huawei_sub", sa.String(255), nullable=True))
    op.create_index(op.f("ix_users_huawei_sub"), "users", ["huawei_sub"], unique=True)


def downgrade() -> None:
    op.drop_index(op.f("ix_users_huawei_sub"), table_name="users")
    op.drop_column("users", "huawei_sub")
