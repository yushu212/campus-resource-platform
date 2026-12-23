"""M1 seat power_type classification and advance booking days setting.

Revision ID: a1f7c3d9e201
Revises: 6cb13fe2a19d
Create Date: 2026-12-24
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "a1f7c3d9e201"
down_revision = "6cb13fe2a19d"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "seats",
        sa.Column("power_type", sa.String(length=16), server_default="none", nullable=False),
    )
    # Backfill pre-existing powered seats to 'fixed' without losing historical data
    op.execute(sa.text("UPDATE seats SET power_type = 'fixed' WHERE has_power = TRUE"))


def downgrade() -> None:
    with op.batch_alter_table("seats") as batch_op:
        batch_op.drop_column("power_type")
