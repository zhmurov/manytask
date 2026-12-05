"""Record teacher confirmations during course setup.

Revision ID: 1f4bd5130c10
Revises: 1f4bd5130c02
"""

import sqlalchemy as sa

from alembic import op

revision = "1f4bd5130c10"
down_revision = "1f4bd5130c02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("courses", sa.Column("setup_confirmations", sa.JSON(), server_default="[]", nullable=False))


def downgrade() -> None:
    op.drop_column("courses", "setup_confirmations")
