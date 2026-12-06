"""Persist the SourceCraft student repository identity and revocation."""

import sqlalchemy as sa
from alembic import op

revision = "9ee209b8e4a5"
down_revision = "6d9209b8e4a5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users_on_courses", sa.Column("rms_repository_id", sa.String(), nullable=True))
    op.add_column(
        "users_on_courses",
        sa.Column("rms_repository_revoked", sa.Boolean(), server_default=sa.false(), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("users_on_courses", "rms_repository_revoked")
    op.drop_column("users_on_courses", "rms_repository_id")
