"""Build persisted semantic chunks for a completed document attempt."""

import json
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Lock

from sqlalchemy import delete, exists, func, select

from app.database import models
from app.database.processed_codec import decode_processed
from app.database.session import session_scope
from app.services.search_embeddings import EMBEDDING_MODEL, MAX_EMBEDDING_CHARS, embed_text, iter_search_chunks

logger = logging.getLogger(__name__)


def index_document(repository, document_id, *, embed=None) -> int:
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
        extraction = row.state_payload.get("current_extraction") or {}

    chunks = list(iter_search_chunks(document, header_sheets))
    if any(chunk.error for chunk in chunks):
        raise ValueError("A source chunk could not be indexed.")
    parts = [(chunk.content, [chunk.source.model_dump(mode="json")])
             for chunk in chunks if chunk.content.strip()]
    for invoice in extraction.get("invoices", []):
        content = json.dumps({key: invoice.get(key) for key in (
            "invoice_number", "invoice_date", "supplier_name", "customer_name",
            "subtotal", "tax", "total", "currency", "line_items")}, ensure_ascii=False)
        for start in range(0, len(content), MAX_EMBEDDING_CHARS):
            parts.append((content[start:start + MAX_EMBEDDING_CHARS], invoice.get("sources", [])))
    embed = embed or embed_text
    vectors = [embed(content) for content, _ in parts]
    with session_scope(repository.factory) as session:
        row = session.get(models.Document, document_id, with_for_update=True)
        if (row is None or row.result_revision != revision or row.processing_attempt != number
                or row.status not in ("completed", "partial_success")):
            raise ValueError("Document changed while indexing.")
        session.execute(delete(models.SearchChunk).where(models.SearchChunk.attempt_id == attempt_id))
        for index, ((content, sources), vector) in enumerate(zip(parts, vectors)):
            session.add(models.SearchChunk(attempt_id=attempt_id, chunk_index=index,
                content=content, sources=sources,
                embedding_model=EMBEDDING_MODEL, embedding_version=f"revision:{revision}",
                embedding=vector))
    return len(parts)


def index_pending(repository) -> None:
    """Try stale and previously unindexed documents once; future runs retry failures."""
    with session_scope(repository.factory) as session:
        current = exists(select(models.SearchChunk.id).join(models.ProcessingAttempt).where(
            models.ProcessingAttempt.document_id == models.Document.id,
            models.ProcessingAttempt.attempt_number == models.Document.processing_attempt,
            models.SearchChunk.embedding_model == EMBEDDING_MODEL,
            models.SearchChunk.embedding_version == func.concat("revision:", models.Document.result_revision),
            models.SearchChunk.embedding.is_not(None)))
        ids = list(session.scalars(select(models.Document.id).where(
            models.Document.status.in_(("completed", "partial_success")), ~current)))
    for document_id in ids:
        try:
            index_document(repository, document_id)
        except Exception as error:
            logger.warning("document_id=%s code=INDEXING_FAILED exception_type=%s", document_id, type(error).__name__)


class SemanticIndexScheduler:
    """Coalesce indexing requests onto a single background thread."""

    def __init__(self, repository):
        self.repository = repository
        self.enabled = hasattr(repository, "factory") and os.environ.get("SEMANTIC_INDEXING_ENABLED", "true").lower() == "true"
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="semantic-index") if self.enabled else None
        self.lock = Lock()
        self.running = False
        self.pending = False

    def request(self) -> None:
        if not self.executor:
            return
        with self.lock:
            self.pending = True
            if not self.running:
                self.running = True
                try:
                    self.executor.submit(self._run)
                except RuntimeError:
                    self.running = False
                    self.pending = False
                    logger.warning("code=INDEX_SCHEDULER_UNAVAILABLE")

    def _run(self) -> None:
        while True:
            with self.lock:
                if not self.pending:
                    self.running = False
                    return
                self.pending = False
            try:
                index_pending(self.repository)
            except Exception as error:
                logger.warning("code=INDEX_SCAN_FAILED exception_type=%s", type(error).__name__)

    def close(self) -> None:
        if self.executor:
            self.executor.shutdown(wait=True)


def main() -> None:
    """Retry indexing of eligible documents using DATABASE_URL and local storage."""
    from pathlib import Path
    from app.database.repository import PostgreSQLDocumentRepository
    directory = Path(os.environ.get("DOCUMENT_STORAGE_DIR", str(Path(__file__).resolve().parents[3] / "uploads" / "documents")))
    repository = PostgreSQLDocumentRepository(os.environ.get("DATABASE_URL"), directory)
    try:
        index_pending(repository)
    finally:
        repository.close()


if __name__ == "__main__":
    main()
