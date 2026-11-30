"""Build persisted semantic chunks for a completed document attempt."""

from sqlalchemy import delete, select

from app.database import models
from app.database.processed_codec import decode_processed
from app.database.session import session_scope
from app.services.search_embeddings import EMBEDDING_MODEL, embed_text, iter_search_chunks


def index_document(repository, document_id, *, embed=embed_text) -> int:
    """Embed outside a transaction and publish only if the result is unchanged.

    The version marker lets a future search exclude an outdated index. Failed
    embedding requests leave existing rows untouched.
    """
    with session_scope(repository.factory) as session:
        row = session.get(models.Document, document_id)
        if row is None:
            raise KeyError(document_id)
        if row.status not in ("completed", "partial_success"):
            raise ValueError("Document is not ready for indexing.")
        revision, number = row.result_revision, row.processing_attempt
        attempt = session.scalar(select(models.ProcessingAttempt).where(
            models.ProcessingAttempt.document_id == document_id,
            models.ProcessingAttempt.attempt_number == number,
        ))
        if attempt is None or "processed" not in attempt.details:
            raise ValueError("Current processing output is unavailable.")
        attempt_id = attempt.id
        document = decode_processed(attempt.details["processed"])
        header_sheets = set(row.header_sheets)

    chunks = list(iter_search_chunks(document, header_sheets))
    if any(chunk.error for chunk in chunks):
        raise ValueError("A source chunk could not be indexed.")
    chunks = [chunk for chunk in chunks if chunk.content.strip()]
    vectors = [embed(chunk.content) for chunk in chunks]
    with session_scope(repository.factory) as session:
        row = session.get(models.Document, document_id, with_for_update=True)
        if (row is None or row.result_revision != revision or row.processing_attempt != number
                or row.status not in ("completed", "partial_success")):
            raise ValueError("Document changed while indexing.")
        session.execute(delete(models.SearchChunk).where(models.SearchChunk.attempt_id == attempt_id))
        for index, (chunk, vector) in enumerate(zip(chunks, vectors)):
            session.add(models.SearchChunk(attempt_id=attempt_id, chunk_index=index,
                content=chunk.content, sources=[chunk.source.model_dump(mode="json")],
                embedding_model=EMBEDDING_MODEL, embedding_version=f"revision:{revision}",
                embedding=vector))
    return len(chunks)
