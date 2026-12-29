"""Add classroom attendance and student violation appeals (M2)."""

import sqlalchemy as sa
from alembic import op

revision = "b3721f0e8a54"
down_revision = "91f3db2c896a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "classroom_applications",
        sa.Column("attendee_count", sa.Integer(), server_default="1", nullable=False),
    )
    op.create_table(
        "violation_appeals",
        sa.Column("id", sa.String(length=40), nullable=False),
        sa.Column("reservation_id", sa.String(length=40), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("reviewer_id", sa.Integer(), nullable=True),
        sa.Column("comment", sa.String(length=500), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["reservation_id"], ["reservations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["reviewer_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("reservation_id", name="uq_violation_appeal_reservation"),
    )
    op.create_index("ix_violation_appeals_reservation_id", "violation_appeals", ["reservation_id"])
    op.create_index("ix_violation_appeals_user_id", "violation_appeals", ["user_id"])
    op.create_index("ix_violation_appeals_status", "violation_appeals", ["status"])

    roles = sa.table(
        "role_definitions",
        sa.column("code", sa.String(length=32)),
        sa.column("permissions", sa.JSON()),
    )
    additions = {
        "student": "reservation:appeal_own",
        "approver_l1": "classroom:appeal_review",
        "approver_l2": "classroom:appeal_review",
    }
    connection = op.get_bind()
    for code, permission in additions.items():
        current = connection.execute(
            sa.select(roles.c.permissions).where(roles.c.code == code)
        ).scalar_one_or_none()
        if current is not None and permission not in current:
            connection.execute(
                roles.update()
                .where(roles.c.code == code)
                .values(permissions=[*current, permission])
            )


def downgrade() -> None:
    op.drop_index("ix_violation_appeals_status", table_name="violation_appeals")
    op.drop_index("ix_violation_appeals_user_id", table_name="violation_appeals")
    op.drop_index("ix_violation_appeals_reservation_id", table_name="violation_appeals")
    op.drop_table("violation_appeals")
    op.drop_column("classroom_applications", "attendee_count")
