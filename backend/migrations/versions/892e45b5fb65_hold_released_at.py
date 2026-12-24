"""Record actual resource release time independently of scheduled end (D-02)."""

import sqlalchemy as sa
from alembic import op

revision = "892e45b5fb65"
down_revision = "a11579eeaa53"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Scheduled end times are not evidence of a historical release.
    op.add_column("resource_holds", sa.Column("released_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text("SELECT 1 FROM resource_holds WHERE released_at IS NOT NULL LIMIT 1")
    ):
        raise RuntimeError(
            "Cannot drop recorded release times. Restore a pre-upgrade backup instead."
        )
    op.drop_column("resource_holds", "released_at")
