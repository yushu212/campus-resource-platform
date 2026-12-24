"""Prevent duplicate active holds for one source and target (INT-01)."""

import sqlalchemy as sa
from alembic import context, op

revision = "a11579eeaa53"
down_revision = "a1f7c3d9e201"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A legacy conflict needs a human decision. Never discard a hold during migration.
    if not context.is_offline_mode():
        duplicate = op.get_bind().scalar(
            sa.text("""
            SELECT 1 FROM resource_holds WHERE active
            GROUP BY module, source_id, resource_type, resource_id
            HAVING COUNT(*) > 1 LIMIT 1
        """)
        )
        if duplicate:
            raise RuntimeError(
                "Found duplicate active resource holds. Review source and target "
                "groups before retrying the migration."
            )
    op.create_index(
        "uq_hold_active_source_target",
        "resource_holds",
        ["module", "source_id", "resource_type", "resource_id"],
        unique=True,
        sqlite_where=sa.text("active IS 1"),
        postgresql_where=sa.text("active IS TRUE"),
    )


def downgrade() -> None:
    op.drop_index("uq_hold_active_source_target", table_name="resource_holds")
