"""Record SHA-256 hashes for original uploaded files.

Revision ID: 7e3a9b2d1c40
Revises: 621ff974d158
"""

from alembic import op
import sqlalchemy as sa

revision = "7e3a9b2d1c40"
down_revision = "621ff974d158"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("content_hash", sa.String(64), nullable=True))
    op.create_index("ix_documents_content_hash", "documents", ["content_hash"])


def downgrade() -> None:
    op.drop_index("ix_documents_content_hash", table_name="documents")
    op.drop_column("documents", "content_hash")
