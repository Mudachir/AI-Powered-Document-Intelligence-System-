"""Require the verified Gemini embedding dimension."""

from alembic import op

revision = "621ff974d158"
down_revision = "5b72d1c8a901"
branch_labels = None
depends_on = None


def upgrade():
    op.create_check_constraint("ck_search_embedding_dimensions", "search_chunks", "embedding IS NULL OR vector_dims(embedding) = 768")


def downgrade():
    op.drop_constraint("ck_search_embedding_dimensions", "search_chunks", type_="check")
