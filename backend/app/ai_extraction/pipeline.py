"""Unified extraction entry points for processed document results."""

from collections.abc import Callable, Iterable, Mapping
from time import perf_counter
from typing import Any

from google import genai

from app.document_processing.models import (
    DocumentResult,
    ProcessingError,
    ProcessingStatus,
)
from app.document_processing.tabular_models import TabularResult

from .chunked_extraction import extract_chunked_document
from .chunking import (
    MAX_CHUNK_CHARACTERS,
    MAX_CHUNK_PAGES,
    MAX_CHUNK_ROWS,
    MAX_DOCUMENT_CHUNKS,
)
from .gemini_client import GeminiResponse, generate_gemini_response
from .models import ExtractionMetrics, InvoiceExtractionResult


def extract_document(
    document: DocumentResult | TabularResult,
    client: genai.Client,
    *,
    max_pages: int = MAX_CHUNK_PAGES,
    max_rows: int = MAX_CHUNK_ROWS,
    max_chars: int = MAX_CHUNK_CHARACTERS,
    max_chunks: int = MAX_DOCUMENT_CHUNKS,
    header_sheets: set[str] | None = None,
    request_fn: Callable[..., GeminiResponse] = generate_gemini_response,
) -> InvoiceExtractionResult:
    """Extract invoices through the existing chunked path."""
    return extract_chunked_document(
        document,
        client,
        max_pages=max_pages,
        max_rows=max_rows,
        max_chars=max_chars,
        max_chunks=max_chunks,
        header_sheets=header_sheets,
        request_fn=request_fn,
    )


def extract_documents(
    documents: Iterable[DocumentResult | TabularResult],
    client: genai.Client,
    *,
    max_pages: int = MAX_CHUNK_PAGES,
    max_rows: int = MAX_CHUNK_ROWS,
    max_chars: int = MAX_CHUNK_CHARACTERS,
    max_chunks: int = MAX_DOCUMENT_CHUNKS,
    header_sheets: set[str] | None = None,
    header_sheets_by_document: Mapping[str, set[str]] | None = None,
    request_fn: Callable[..., GeminiResponse] = generate_gemini_response,
) -> list[InvoiceExtractionResult]:
    """Extract documents sequentially with optional confirmed sheet headers."""
    results: list[InvoiceExtractionResult] = []
    for document in documents:
        start_time = perf_counter()
        try:
            document_headers = (
                header_sheets_by_document.get(document.document_id, header_sheets)
                if header_sheets_by_document is not None
                else header_sheets
            )
            result = extract_document(
                document,
                client,
                max_pages=max_pages,
                max_rows=max_rows,
                max_chars=max_chars,
                max_chunks=max_chunks,
                header_sheets=document_headers,
                request_fn=request_fn,
            )
        except Exception:
            result = InvoiceExtractionResult(
                document_id=document.document_id,
                filename=document.filename,
                file_type=document.file_type,
                status=ProcessingStatus.FAILED,
                metrics=ExtractionMetrics(
                    processing_time_seconds=perf_counter() - start_time
                ),
                warnings=list(document.warnings),
                errors=[
                    *document.errors,
                    ProcessingError(
                        error_code="DOCUMENT_EXTRACTION_ERROR",
                        stage="ai_extraction",
                        message="Unexpected document extraction failure.",
                    ),
                ],
            )
        results.append(result)
    return results


def serialize_extraction_results(
    results: Iterable[InvoiceExtractionResult],
) -> dict[str, Any]:
    """Build a JSON-compatible summary without changing batch result types."""
    documents = list(results)
    return {
        "total_documents": len(documents),
        "total_invoices": sum(result.invoice_count for result in documents),
        "documents": [result.model_dump(mode="json") for result in documents],
    }
