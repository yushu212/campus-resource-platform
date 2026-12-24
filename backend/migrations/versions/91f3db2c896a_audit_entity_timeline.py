"""Index the admin audit trail by entity and stable event order (D-02)."""

from alembic import op

revision = "91f3db2c896a"
down_revision = "892e45b5fb65"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Both supported databases can scan the ordered suffix in reverse.
    op.create_index(
        "ix_audit_entity_timeline",
        "audit_events",
        ["entity_type", "entity_id", "created_at", "id"],
    )


def downgrade() -> None:
    op.drop_index("ix_audit_entity_timeline", table_name="audit_events")
