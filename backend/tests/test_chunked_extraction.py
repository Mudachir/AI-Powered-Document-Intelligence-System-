"""Verify bounded chunking and conservative invoice continuation."""

import json
from decimal import Decimal
from unittest.mock import Mock, patch

import pandas as pd
from pandas.testing import assert_frame_equal
import pytest

from app.ai_extraction.chunked_extraction import (
    extract_chunked_document,
    reconcile_boundary,
)
from app.ai_extraction.chunking import (
    DocumentChunk,
    MAX_PROMPT_TOKENS,
    iter_page_chunks,
    iter_tabular_chunks,
)
from app.ai_extraction.gemini_client import GeminiResponse
from app.ai_extraction.models import (
    ExtractionMetrics,
    InvoiceData,
    InvoiceLineItem,
    SourceReference,
)
from app.document_processing.models import (
    DocumentMetadata,
    DocumentResult,
    PageResult,
    ProcessingError,
    ProcessingStatus,
)
from app.document_processing.tabular_models import TabularResult


def _document(
    texts: list[str],
    status: ProcessingStatus = ProcessingStatus.SUCCESS,
) -> DocumentResult:
    return DocumentResult(
        document_id="test-document",
        filename="test.pdf",
        file_type="pdf",
        status=status,
        metadata=DocumentMetadata(file_size_bytes=100, page_count=len(texts)),
        pages=[
            PageResult(page_number=index, status=ProcessingStatus.SUCCESS, text=text)
            for index, text in enumerate(texts, start=1)
        ],
    )


def _table(dataframe: pd.DataFrame) -> TabularResult:
    return TabularResult(
        document_id="test-csv",
        filename="test.csv",
        file_type="csv",
        status=ProcessingStatus.SUCCESS,
        metadata=DocumentMetadata(file_size_bytes=100),
        dataframes={"CSV": dataframe},
    )


def _response(
    invoices: list[dict[str, object]],
    metrics: ExtractionMetrics | None = None,
) -> GeminiResponse:
    return GeminiResponse(
        text=json.dumps({"invoices": invoices}),
        metrics=metrics if metrics is not None else ExtractionMetrics(
            api_requests=1, successful_requests=1
        ),
    )


def _client(tokens: int = 100) -> Mock:
    client = Mock()
    client.models.count_tokens.return_value.total_tokens = tokens
    return client


def test_large_pdf_chunks_cover_all_1000_pages() -> None:
    document = _document(["Invoice text"] * 1000)
    chunks = list(iter_page_chunks(document))
    assert len(chunks) == 200
    assert [page for chunk in chunks for page in chunk.source.page_numbers] == list(
        range(1, 1001)
    )


def test_oversized_page_is_split_without_losing_text() -> None:
    chunks = list(iter_page_chunks(_document(["A" * 500]), max_chars=128))
    assert all(len(chunk.content) <= 128 for chunk in chunks)
    restored = "".join(chunk.content.split("\n", 1)[1] for chunk in chunks)
    assert restored == "A" * 500


def test_tabular_row_chunks_preserve_positions() -> None:
    dataframe = pd.DataFrame({"value": range(250)})
    chunks = list(iter_tabular_chunks(_table(dataframe), max_rows=100))
    assert len(chunks) == 3
    assert chunks[0].source.row_start == 1
    assert chunks[-1].source.row_end == 250
    assert len(dataframe) == 250


def test_revised_default_tabular_row_limit() -> None:
    dataframe = pd.DataFrame({"value": range(45)})
    chunks = list(iter_tabular_chunks(_table(dataframe)))
    assert [(chunk.source.row_start, chunk.source.row_end) for chunk in chunks] == [
        (1, 20), (21, 40), (41, 45),
    ]


def test_supported_continuation() -> None:
    first = InvoiceData(
        invoice_number="001",
        supplier_name="ABC",
        subtotal="100",
        sources=[SourceReference(page_numbers=[1])],
    )
    second = InvoiceData(
        invoice_number="001",
        supplier_name="ABC",
        total="125",
        sources=[SourceReference(page_numbers=[2])],
    )
    chunk = DocumentChunk("Continued from previous page", second.sources[0])
    assert reconcile_boundary([first], [second], chunk)
    assert first.total == Decimal("125")
    assert first.tax is None


def test_uncertain_boundary_keeps_invoices_separate() -> None:
    first = InvoiceData(
        invoice_number="001", supplier_name="ABC",
        sources=[SourceReference(page_numbers=[1])],
    )
    second = InvoiceData(
        invoice_number="001", supplier_name="ABC",
        sources=[SourceReference(page_numbers=[2])],
    )
    assert not reconcile_boundary(
        [first], [second], DocumentChunk("Invoice 001", second.sources[0])
    )
    assert second.issues[0].issue_type == "ambiguous"


def test_document_chunk_budget_preserves_first_result() -> None:
    document = _document(["Invoice A", "Invoice B"])
    request = Mock(return_value=_response([{"invoice_number": "001"}]))
    result = extract_chunked_document(
        document, _client(), max_pages=1, max_chunks=1, request_fn=request
    )
    assert result.invoice_count == 1
    assert result.status == ProcessingStatus.PARTIAL_SUCCESS
    assert any(error.error_code == "CHUNK_LIMIT" for error in result.errors)
    request.assert_called_once()


def test_prompt_token_limit_skips_generation() -> None:
    request = Mock()
    client = _client(MAX_PROMPT_TOKENS + 1)
    result = extract_chunked_document(
        _document(["Invoice A"]), client, request_fn=request
    )
    request.assert_not_called()
    assert result.status == ProcessingStatus.FAILED
    assert result.errors[0].error_code == "TOKEN_LIMIT"
    assert result.metrics.api_requests == 0
    client.models.count_tokens.assert_called_once()


def test_multiple_invoices_in_one_chunk_remain_separate() -> None:
    result = extract_chunked_document(
        _document(["Two invoices"]),
        _client(),
        request_fn=Mock(return_value=_response([
            {"invoice_number": "001"}, {"invoice_number": "002"}
        ])),
    )
    assert result.status == ProcessingStatus.SUCCESS
    assert [invoice.invoice_number for invoice in result.invoices] == ["001", "002"]
    assert all(invoice.sources[0].page_numbers == [1] for invoice in result.invoices)


def test_multiple_chunks_aggregate_provider_metrics() -> None:
    responses = [
        _response(
            [{"invoice_number": "001"}],
            ExtractionMetrics(
                api_requests=1, successful_requests=1,
                input_tokens=10, output_tokens=5, total_tokens=15,
            ),
        ),
        _response(
            [{"invoice_number": "002"}],
            ExtractionMetrics(
                api_requests=1, successful_requests=1,
                input_tokens=20, output_tokens=7, total_tokens=27,
            ),
        ),
    ]
    client = _client()
    request = Mock(side_effect=responses)
    result = extract_chunked_document(
        _document(["First invoice", "Second invoice"]),
        client, max_pages=1, request_fn=request,
    )
    assert result.status == ProcessingStatus.SUCCESS
    assert [invoice.invoice_number for invoice in result.invoices] == ["001", "002"]
    assert result.metrics.api_requests == 2
    assert result.metrics.successful_requests == 2
    assert result.metrics.input_tokens == 30
    assert result.metrics.output_tokens == 12
    assert result.metrics.total_tokens == 42
    assert result.metrics.processing_time_seconds is not None
    assert client.models.count_tokens.call_count == 2
    assert request.call_count == 2
    assert result.invoices[0].sources[0].page_numbers == [1]
    assert result.invoices[1].sources[0].page_numbers == [2]
    assert "chunk coverage" in result.warnings[-1]


def test_failed_chunk_preserves_later_success_and_counts() -> None:
    failed = GeminiResponse(
        text=None,
        metrics=ExtractionMetrics(api_requests=1, failed_requests=1),
        error=ProcessingError(
            error_code="GEMINI_API_503", stage="ai_extraction", message="Unavailable."
        ),
    )
    request = Mock(side_effect=[failed, _response([{"invoice_number": "002"}])])
    result = extract_chunked_document(
        _document(["First", "Second"]), _client(),
        max_pages=1, request_fn=request,
    )
    assert result.status == ProcessingStatus.PARTIAL_SUCCESS
    assert [invoice.invoice_number for invoice in result.invoices] == ["002"]
    assert result.metrics.api_requests == 2
    assert result.metrics.failed_requests == 1
    assert result.metrics.successful_requests == 1
    assert result.errors[0].error_code == "GEMINI_API_503"


def test_unexpected_request_exception_isolated_without_leaking_details() -> None:
    request = Mock(side_effect=[
        RuntimeError("sensitive request detail"),
        _response([{"invoice_number": "002"}]),
    ])
    result = extract_chunked_document(
        _document(["First", "Second"]), _client(),
        max_pages=1, request_fn=request,
    )
    assert result.status == ProcessingStatus.PARTIAL_SUCCESS
    assert result.invoice_count == 1
    assert result.invoices[0].invoice_number == "002"
    assert result.errors[0].error_code == "CHUNK_REQUEST_ERROR"
    assert "sensitive request detail" not in result.errors[0].message
    assert request.call_count == 2


def test_conflicting_financial_fragments_remain_separate() -> None:
    first = InvoiceData(
        invoice_number="001", supplier_name="ABC", total="100.00",
        sources=[SourceReference(page_numbers=[1])],
    )
    second = InvoiceData(
        invoice_number="001", supplier_name="ABC", total="125.00",
        sources=[SourceReference(page_numbers=[2])],
    )
    chunk = DocumentChunk("Invoice continued from previous page", second.sources[0])
    assert not reconcile_boundary([first], [second], chunk)
    assert first.total == Decimal("100.00")
    assert second.total == Decimal("125.00")
    assert second.issues[0].issue_type == "conflicting"


def test_failed_intermediate_chunk_prevents_fragment_merge() -> None:
    chunks = [
        DocumentChunk("Invoice 001", SourceReference(page_numbers=[1])),
        DocumentChunk(
            "", SourceReference(page_numbers=[2]), error="Source page processing failed."
        ),
        DocumentChunk(
            "Invoice continued from previous page",
            SourceReference(page_numbers=[2]),
        ),
    ]
    request = Mock(side_effect=[
        _response([{"invoice_number": "001", "supplier_name": "ABC"}]),
        _response([{"invoice_number": "001", "supplier_name": "ABC"}]),
    ])
    with patch(
        "app.ai_extraction.chunked_extraction.iter_page_chunks",
        return_value=iter(chunks),
    ):
        result = extract_chunked_document(
            _document(["First", "Second"]), _client(), request_fn=request
        )
    assert result.invoice_count == 2
    assert result.status == ProcessingStatus.PARTIAL_SUCCESS
    assert any(error.error_code == "CHUNK_ERROR" for error in result.errors)


def test_supported_merge_retains_legitimate_repeated_items() -> None:
    first = InvoiceData(
        invoice_number="001", supplier_name="ABC",
        line_items=[InvoiceLineItem(description="Repeated item")],
        sources=[SourceReference(page_numbers=[1])],
    )
    second = InvoiceData(
        invoice_number="001", supplier_name="ABC",
        line_items=[InvoiceLineItem(description="Repeated item")],
        sources=[SourceReference(page_numbers=[2])],
    )
    chunk = DocumentChunk("Invoice continued from previous page", second.sources[0])
    assert reconcile_boundary([first], [second], chunk)
    assert len(first.line_items) == 2
    assert [source.page_numbers for source in first.sources] == [[1], [2]]


def test_missing_token_usage_remains_null() -> None:
    responses = [
        _response(
            [{"invoice_number": "001"}],
            ExtractionMetrics(api_requests=1, successful_requests=1,
                              input_tokens=10, output_tokens=5, total_tokens=15),
        ),
        _response([{"invoice_number": "002"}]),
    ]
    result = extract_chunked_document(
        _document(["First", "Second"]), _client(),
        max_pages=1, request_fn=Mock(side_effect=responses),
    )
    assert result.metrics.api_requests == 2
    assert result.metrics.input_tokens is None
    assert result.metrics.output_tokens is None
    assert result.metrics.total_tokens is None


def test_oversized_spreadsheet_row_is_reported() -> None:
    document = _table(pd.DataFrame([["X" * 500]]))
    chunks = list(iter_tabular_chunks(document, max_chars=128))
    assert len(chunks) == 1
    assert chunks[0].content == ""
    assert chunks[0].source.row_start == chunks[0].source.row_end == 1
    assert chunks[0].error == "Single row exceeds the character limit."
    client = _client()
    request = Mock()
    result = extract_chunked_document(
        document, client, max_chars=128, request_fn=request
    )
    assert result.status == ProcessingStatus.FAILED
    assert result.errors[0].error_code == "CHUNK_ERROR"
    request.assert_not_called()
    client.models.count_tokens.assert_not_called()


def test_tabular_chunks_preserve_dataframe_and_repeat_headers_only_when_named() -> None:
    dataframe = pd.DataFrame([["ID", "Amount"], ["0001", "10"], ["0002", "20"]])
    original = dataframe.copy(deep=True)
    document = _table(dataframe)
    chunks = list(iter_tabular_chunks(document, max_rows=2, header_sheets={"CSV"}))
    assert len(chunks) == 2
    assert chunks[1].source.row_start == chunks[1].source.row_end == 3
    assert "Repeated column header (context only):" in chunks[1].content
    assert "ID,Amount\n" in chunks[1].content
    assert "0002,20\n" in chunks[1].content
    assert "\r\n" not in chunks[1].content
    assert_frame_equal(dataframe, original)
    without_headers = list(iter_tabular_chunks(document, max_rows=2))
    assert "Repeated column header" not in without_headers[1].content


def test_empty_and_failed_documents_issue_no_requests() -> None:
    client = _client()
    request = Mock()
    empty = extract_chunked_document(_document([]), client, request_fn=request)
    assert empty.status == ProcessingStatus.FAILED
    assert empty.errors[0].error_code == "NO_USABLE_CHUNKS"

    failed_document = _document(["Text"], ProcessingStatus.FAILED)
    failed = extract_chunked_document(
        failed_document, client, request_fn=request
    )
    assert failed.status == ProcessingStatus.FAILED
    assert failed.errors[0].error_code == "TASK1_FAILED"
    request.assert_not_called()
    client.models.count_tokens.assert_not_called()


def test_token_count_failure_keeps_prior_result_and_stops() -> None:
    client = _client()
    client.models.count_tokens.side_effect = [
        Mock(total_tokens=100), RuntimeError("token check unavailable")
    ]
    request = Mock(return_value=_response([{"invoice_number": "001"}]))
    result = extract_chunked_document(
        _document(["First", "Second"]), client,
        max_pages=1, request_fn=request,
    )
    assert result.invoice_count == 1
    assert result.status == ProcessingStatus.PARTIAL_SUCCESS
    assert result.errors[0].error_code == "TOKEN_COUNT_FAILED"
    assert result.metrics.api_requests == 1
    request.assert_called_once()


def test_invalid_chunk_budget_is_rejected() -> None:
    with pytest.raises(ValueError, match="Chunk budget must be positive"):
        extract_chunked_document(_document(["Text"]), _client(), max_chunks=0)
