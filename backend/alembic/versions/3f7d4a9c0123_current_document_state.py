"""Preserve the current result separately from immutable attempt snapshots."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "3f7d4a9c0123"
down_revision = "2c8932b8f3a1"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("documents", sa.Column("state_payload", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")))


def downgrade():
    op.drop_column("documents", "state_payload")
