"""Empresas = páginas: sus conexiones pasan a ser seguidores

Las empresas ya no se conectan, solo se siguen. Para las que ya existían:
quien estaba conectado (o tenía una solicitud pendiente) con una empresa
pasa a seguirla, y la conexión queda cancelada. Las conversaciones no se
tocan (un chat ya iniciado sigue abierto).

Revision ID: c4d6e8f0a2b3
Revises: b3c5d7e9f1a2
Create Date: 2026-12-01
"""

from collections.abc import Sequence

from alembic import op

revision: str = "c4d6e8f0a2b3"
down_revision: str | None = "b3c5d7e9f1a2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1) La persona (no empresa) sigue a la empresa.
    op.execute(
        """
        INSERT INTO follows (follower_id, followed_id)
        SELECT DISTINCT
            CASE WHEN rq.account_type = 'company'
                 THEN cr.receiver_id ELSE cr.requester_id END,
            CASE WHEN rq.account_type = 'company'
                 THEN cr.requester_id ELSE cr.receiver_id END
        FROM contact_requests cr
        JOIN users rq ON rq.id = cr.requester_id
        JOIN users rv ON rv.id = cr.receiver_id
        WHERE cr.status IN ('pending', 'accepted')
          AND (rq.account_type = 'company') <> (rv.account_type = 'company')
        ON CONFLICT DO NOTHING
        """
    )
    # 2) Ninguna conexión con una empresa queda activa.
    op.execute(
        """
        UPDATE contact_requests cr
        SET status = 'cancelled'
        FROM users rq, users rv
        WHERE rq.id = cr.requester_id
          AND rv.id = cr.receiver_id
          AND cr.status IN ('pending', 'accepted')
          AND (rq.account_type = 'company' OR rv.account_type = 'company')
        """
    )


def downgrade() -> None:
    # No se puede saber qué seguidores venían de una conexión: no se revierte.
    pass
