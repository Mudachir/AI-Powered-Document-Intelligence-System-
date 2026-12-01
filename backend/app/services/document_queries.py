"""Read document status, results and process-local keyword search projections."""

from uuid import UUID

from fastapi import HTTPException

from app.api.schemas import DocumentResultsResponse, SearchResponse
from app.config import DEFAULT_CONFIG
from app.storage.models import JobStatus
from app.storage.repository import DocumentRepository
from app.validation.models import ValidationStatus


def _get_document(repository: DocumentRepository, document_id: UUID):
    try:
        return repository.get_document(document_id)
    except KeyError:
        raise HTTPException(status_code=404) from None


def document_status(repository: DocumentRepository, document_id: UUID):
    """Return only the lightweight polling projection."""
    try:
        result = repository.get_document_status(document_id)
    except KeyError:
        raise HTTPException(status_code=404) from None
    if result.error:
        safe_messages = {
            "PROCESSING_INTERRUPTED": "Document processing was interrupted.",
            "GEMINI_CONFIGURATION_ERROR": "Extraction service configuration is unavailable.",
            "DOCUMENT_PROCESSING_FAILED": "Document processing failed.",
            "EXTRACTION_INCOMPLETE": "Information extraction was unsuccessful or incomplete.",
            "VALIDATION_FAILED": "Financial validation failed.",
            "JOB_FAILED": "The processing job failed unexpectedly.",
        }
        result.error.message = safe_messages.get(
            result.error.code, "Document processing was unsuccessful or incomplete."
        )
    return result


def document_results(repository: DocumentRepository, document_id: UUID) -> DocumentResultsResponse:
    """Return a consistent, defensive snapshot without filesystem references."""
    record = _get_document(repository, document_id)
    extraction = record.current_extraction
    if record.status in (JobStatus.QUEUED, JobStatus.PROCESSING) or extraction is None:
        raise HTTPException(status_code=409)
    if record.status == JobStatus.FAILED and not extraction.invoices:
        raise HTTPException(status_code=409)
    if record.status == JobStatus.PARTIAL_SUCCESS and not extraction.invoices:
        raise HTTPException(status_code=409)
    # Task 1 errors may contain raw filesystem or exception details. Keep the
    # structured code and location but do not expose their messages to clients.
    for result in (record.original_extraction, record.current_extraction, record.validation_result):
        if result:
            for error in result.errors:
                error.message = "Processing error; see error code."
    return DocumentResultsResponse(
        document_id=record.document_id, batch_id=record.batch_id,
        filename=record.original_filename, status=record.status,
        validation_status=record.validation_status, revision=record.result_revision,
        original_extraction=record.original_extraction, extraction=record.current_extraction,
        validation=record.validation_result, corrections=record.correction_history,
        approvals=record.approval_history,
    )


def search_documents(
    repository: DocumentRepository, *, q: str | None, file_type: str | None,
    status: JobStatus | None, validation_status: ValidationStatus | None,
    batch_id: UUID | None, limit: int, offset: int, max_limit: int, mode: str = "keyword",
    deduplicate: bool = False,
) -> SearchResponse:
    """Filter immutable projections without reading files or invoking processing."""
    if limit < 1 or limit > max_limit or offset < 0:
        raise HTTPException(status_code=422)
    normalized_type = None
    if file_type is not None:
        value = file_type.strip().casefold().lstrip(".")
        normalized_type = DEFAULT_CONFIG.supported_formats.get("." + value)
        if normalized_type is None:
            raise HTTPException(status_code=422)
    keyword = q.strip().casefold() if q else ""
    if mode == "semantic":
        from app.api.errors import OperationError
        from app.services.search_embeddings import embed_text, EmbeddingUnavailable
        if not q or not q.strip() or len(q.strip()) > 2000:
            raise HTTPException(status_code=422)
        if not hasattr(repository, "semantic_search_page"):
            raise OperationError(503, "SEMANTIC_UNAVAILABLE", "Semantic search is unavailable.")
        try:
            vector = embed_text(q.strip(), query=True)
        except EmbeddingUnavailable:
            raise OperationError(503, "SEMANTIC_UNAVAILABLE", "Semantic search is unavailable.") from None
        total, documents = repository.semantic_search_page(vector=vector, file_type=normalized_type,
            status=status, validation_status=validation_status, batch_id=batch_id,
            limit=limit, offset=offset, **({"deduplicate": True} if deduplicate else {}))
        return SearchResponse(total=total, limit=limit, offset=offset, documents=documents)
    if hasattr(repository, "search_page"):
        total, documents = repository.search_page(keyword=keyword, file_type=normalized_type,
            status=status, validation_status=validation_status, batch_id=batch_id,
            limit=limit, offset=offset, **({"deduplicate": True} if deduplicate else {}))
        return SearchResponse(total=total, limit=limit, offset=offset, documents=documents)
    matches = []
    for summary, terms in repository.search_snapshot():
        if normalized_type is not None and summary.file_type != normalized_type:
            continue
        if status is not None and summary.status != status:
            continue
        if validation_status is not None and summary.validation_status != validation_status:
            continue
        if batch_id is not None and summary.batch_id != batch_id:
            continue
        if keyword and not any(keyword in value.casefold() for value in terms):
            continue
        matches.append(summary)
    matches.sort(key=lambda item: (-item.created_at.timestamp(), str(item.document_id)))
    if deduplicate:
        matches.sort(key=lambda item: (item.created_at, str(item.document_id)))
        seen = set()
        unique = []
        for item in matches:
            digest = repository.get_document(item.document_id).content_hash
            key = digest or str(item.document_id)
            if key not in seen:
                seen.add(key)
                unique.append(item)
        matches = sorted(unique, key=lambda item: (-item.created_at.timestamp(), str(item.document_id)))
    return SearchResponse(total=len(matches), limit=limit, offset=offset,
                          documents=matches[offset:offset + limit])
