"""Store Python-casefolded search terms for database-side filtering."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from app.database.search_projection import search_terms

revision = "5b72d1c8a901"
down_revision = "3f7d4a9c0123"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("documents", sa.Column("search_terms", JSONB(), nullable=False,
                                        server_default=sa.text("'[]'::jsonb")))
    op.execute("CREATE INDEX ix_documents_created_id ON documents (created_at DESC, id ASC)")
    connection = op.get_bind()
    documents = connection.execute(sa.text("SELECT id, original_filename, state_payload FROM documents")).mappings()
    update = sa.text("UPDATE documents SET search_terms = :terms WHERE id = :document_id").bindparams(
        sa.bindparam("terms", type_=JSONB()))
    for document in documents:
        details = connection.execute(sa.text("SELECT details FROM processing_attempts WHERE document_id = :id AND details ? 'processed' ORDER BY attempt_number DESC LIMIT 1"), {"id": document["id"]}).scalar()
        terms = search_terms(document["original_filename"], document["state_payload"].get("current_extraction"), details.get("processed") if details else None)
        connection.execute(update, {"terms": terms, "document_id": document["id"]})


def downgrade():
    op.drop_index("ix_documents_created_id", table_name="documents")
    op.drop_column("documents", "search_terms")
