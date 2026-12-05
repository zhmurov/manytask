"""Record terminal CI status on each submission run.

Revision ID: 8cd4a935761e
Revises: 09f2e89a05b1
"""

import sqlalchemy as sa
from alembic import op

revision = "8cd4a935761e"
down_revision = "09f2e89a05b1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("submission_runs", sa.Column("outcome", sa.String(), nullable=True))
    op.add_column("submission_runs", sa.Column("failure_stage", sa.String(), nullable=True))
    op.add_column("submission_runs", sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    for name in ("completed_at", "failure_stage", "outcome"):
        op.drop_column("submission_runs", name)
