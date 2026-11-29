"""Sequential chunk extraction with conservative invoice reconciliation."""

import re
from collections.abc import Callable
from time import perf_counter

from google import genai

from app.document_processing.models import (
    DocumentResult,
    ProcessingError,
    ProcessingStatus,
)
from app.document_processing.tabular_models import TabularResult

from .chunking import (
    DocumentChunk,
    MAX_CHUNK_CHARACTERS,
    MAX_CHUNK_PAGES,
    MAX_CHUNK_ROWS,
    MAX_DOCUMENT_CHUNKS,
    MAX_PROMPT_TOKENS,
    iter_page_chunks,
    iter_tabular_chunks,
)
from .gemini_client import GEMINI_MODEL, GeminiResponse, generate_gemini_response
from .models import ExtractionIssue, ExtractionMetrics, InvoiceData, InvoiceExtractionResult
from .prompts import (
    GEMINI_RESPONSE_SCHEMA,
    INVOICE_NUMERIC_FIELDS,
    INVOICE_TEXT_FIELDS,
    build_structured_extraction_prompt,
)
from .response_parser import parse_invoice_response


def reconcile_boundary(
    previous: list[InvoiceData],
    current: list[InvoiceData],
    chunk: DocumentChunk,
) -> bool:
    """Merge adjacent fragments only with explicit continuation evidence."""
    if not previous or not current:
        return False

    left, right = previous[-1], current[0]
    if not left.sources or not right.sources:
        return False
    a, b = left.sources[-1], right.sources[0]

    adjacent = (
        bool(a.page_numbers and b.page_numbers)
        and b.page_numbers[0] in {a.page_numbers[-1], a.page_numbers[-1] + 1}
    ) or (
        a.sheet_name is not None
        and a.sheet_name == b.sheet_name
        and a.row_end is not None
        and b.row_start == a.row_end + 1
    )
    if not adjacent:
        return False

    if (
        left.invoice_number
        and right.invoice_number
        and left.invoice_number != right.invoice_number
    ):
        return False

    same_identity = bool(
        left.invoice_number
        and left.invoice_number == right.invoice_number
        and left.supplier_name
        and left.supplier_name == right.supplier_name
    )
    continuation = re.search(
        r"invoice continued|continued from (the )?previous (page|row)",
        chunk.content[:500],
        re.IGNORECASE,
    )
    fields = INVOICE_TEXT_FIELDS + INVOICE_NUMERIC_FIELDS
    conflicts = [
        name
        for name in fields
        if getattr(left, name) is not None
        and getattr(right, name) is not None
        and getattr(left, name) != getattr(right, name)
    ]

    if (
        same_identity
        and continuation
        and not conflicts
        and len(previous) == len(current) == 1
    ):
        for name in fields:
            if getattr(left, name) is None:
                setattr(left, name, getattr(right, name))
        left.line_items.extend(right.line_items)
        left.sources.extend(right.sources)
        left.issues.extend(right.issues)
        return True

    right.issues.append(
        ExtractionIssue(
            field_name="invoice_boundary",
            issue_type="conflicting" if conflicts else "ambiguous",
            message="Possible continuation; automatic merge not supported.",
        )
    )
    return False


def extract_chunked_document(
    document: DocumentResult | TabularResult,
    client: genai.Client,
    max_pages: int = MAX_CHUNK_PAGES,
    max_rows: int = MAX_CHUNK_ROWS,
    max_chars: int = MAX_CHUNK_CHARACTERS,
    max_chunks: int = MAX_DOCUMENT_CHUNKS,
    header_sheets: set[str] | None = None,
    request_fn: Callable[..., GeminiResponse] = generate_gemini_response,
) -> InvoiceExtractionResult:
    """Extract invoices sequentially from bounded Task 1 content."""
    if max_chunks < 1:
        raise ValueError("Chunk budget must be positive.")

    start_time = perf_counter()
    invoices: list[InvoiceData] = []
    previous: list[InvoiceData] = []
    usage: list[ExtractionMetrics] = []
    problems = list(document.errors)
    warnings = list(document.warnings)
    usable_chunks = 0

    def add_error(code: str, message: str) -> None:
        problems.append(
            ProcessingError(
                error_code=code,
                stage="chunk_extraction",
                message=message,
                recoverable=True,
            )
        )

    if document.status == ProcessingStatus.FAILED:
        chunks = iter(())
        add_error("TASK1_FAILED", "Document processing failed.")
    elif isinstance(document, DocumentResult):
        chunks = iter_page_chunks(document, max_pages, max_chars)
    else:
        chunks = iter_tabular_chunks(document, max_rows, max_chars, header_sheets)

    for index, chunk in enumerate(chunks, start=1):
        if index > max_chunks:
            add_error("CHUNK_LIMIT", "Document chunk budget exceeded.")
            break
        if chunk.error:
            add_error("CHUNK_ERROR", f"Chunk {index}: {chunk.error}")
            previous = []
            continue

        prompt = build_structured_extraction_prompt(chunk.content)
        prompt += (
            "\nExtract only information from this chunk. "
            "Repeated column headers are context only. "
            "Do not invent missing invoice information."
        )
        try:
            count = client.models.count_tokens(
                model=GEMINI_MODEL, contents=prompt
            ).total_tokens
            if count is None:
                raise ValueError("Token count unavailable.")
        except Exception:
            add_error("TOKEN_COUNT_FAILED", f"Chunk {index}: token check failed.")
            break

        if count > MAX_PROMPT_TOKENS:
            add_error("TOKEN_LIMIT", f"Chunk {index}: prompt exceeds token budget.")
            previous = []
            continue

        try:
            response = request_fn(
                client=client,
                prompt=prompt,
                model=GEMINI_MODEL,
                response_schema=GEMINI_RESPONSE_SCHEMA,
            )
        except Exception as error:
            add_error(
                "CHUNK_REQUEST_ERROR",
                f"Chunk {index}: request failed ({type(error).__name__}).",
            )
            previous = []
            continue
        usage.append(response.metrics)
        if not response.success:
            if response.error:
                problems.append(response.error)
            else:
                add_error("EMPTY_RESPONSE", f"Chunk {index}: no response.")
            previous = []
            continue

        assert response.text is not None
        current, parsing_errors = parse_invoice_response(response.text)
        problems.extend(parsing_errors)
        if current or not parsing_errors:
            usable_chunks += 1
        for invoice in current:
            invoice.sources = [chunk.source.model_copy(deep=True)]

        merged = (
            not parsing_errors and reconcile_boundary(previous, current, chunk)
        )
        if merged:
            previous = [invoices[-1]]
        else:
            invoices.extend(current)
            previous = current if not parsing_errors else []

    def sum_tokens(name: str) -> int | None:
        values = [getattr(item, name) for item in usage]
        return sum(values) if values and None not in values else None

    metrics = ExtractionMetrics(
        processing_time_seconds=perf_counter() - start_time,
        api_requests=sum(item.api_requests for item in usage),
        successful_requests=sum(item.successful_requests for item in usage),
        failed_requests=sum(item.failed_requests for item in usage),
        input_tokens=sum_tokens("input_tokens"),
        output_tokens=sum_tokens("output_tokens"),
        total_tokens=sum_tokens("total_tokens"),
    )

    has_issues = any(
        invoice.issues or any(item.issues for item in invoice.line_items)
        for invoice in invoices
    )
    if not usable_chunks:
        status = ProcessingStatus.FAILED
        if not problems:
            add_error("NO_USABLE_CHUNKS", "No usable content was extracted.")
    elif problems or has_issues or document.status == ProcessingStatus.PARTIAL_SUCCESS:
        status = ProcessingStatus.PARTIAL_SUCCESS
    else:
        status = ProcessingStatus.SUCCESS

    if invoices:
        warnings.append(
            "Source references indicate chunk coverage, not exact field locations."
        )

    return InvoiceExtractionResult(
        document_id=document.document_id,
        filename=document.filename,
        file_type=document.file_type,
        status=status,
        invoices=invoices,
        metrics=metrics,
        warnings=warnings,
        errors=problems,
    )
