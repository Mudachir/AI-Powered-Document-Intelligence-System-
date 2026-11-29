"""Exercise unified extraction with mocked Gemini requests."""

import json
from decimal import Decimal
from unittest.mock import Mock, patch

import pandas as pd
import pymupdf
import pytest

from app.ai_extraction.gemini_client import GeminiResponse
from app.ai_extraction.models import ExtractionMetrics, InvoiceExtractionResult
from app.ai_extraction.pipeline import extract_document, extract_documents
from app.document_processing.models import (
    DocumentMetadata,
    DocumentResult,
    PageResult,
    ProcessingError,
    ProcessingStatus,
)
from app.document_processing.pipeline import process_batch
from app.document_processing.tabular_models import TabularResult


def _client() -> Mock:
    client = Mock()
    client.models.count_tokens.return_value.total_tokens = 100
    return client


def _document(
    filename: str = "invoice.pdf",
    file_type: str = "pdf",
    texts: tuple[str, ...] = ("Invoice 000123",),
    status: ProcessingStatus = ProcessingStatus.SUCCESS,
) -> DocumentResult:
    return DocumentResult(
        document_id=f"id-{filename}",
        filename=filename,
        file_type=file_type,
        status=status,
        metadata=DocumentMetadata(file_size_bytes=100, page_count=len(texts)),
        pages=[
            PageResult(page_number=index, status=ProcessingStatus.SUCCESS, text=text)
            for index, text in enumerate(texts, start=1)
        ],
    )


def _table(
    filename: str = "invoice.xlsx", file_type: str = "xlsx"
) -> TabularResult:
    return TabularResult(
        document_id=f"id-{filename}",
        filename=filename,
        file_type=file_type,
        status=ProcessingStatus.SUCCESS,
        metadata=DocumentMetadata(file_size_bytes=100, sheet_count=1),
        dataframes={"Invoices": pd.DataFrame([["ID", "Amount"], ["000123", "10"]])},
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


@pytest.mark.parametrize(
    ("filename", "file_type", "tabular"),
    [
        ("invoice.pdf", "pdf", False),
        ("invoice.jpg", "jpeg", False),
        ("invoice.png", "png", False),
        ("invoice.tiff", "tiff", False),
        ("invoice.xls", "xls", True),
        ("invoice.xlsx", "xlsx", True),
        ("invoice.csv", "csv", True),
    ],
)
def test_single_document_accepts_supported_task1_results(
    filename: str, file_type: str, tabular: bool
) -> None:
    document = _table(filename, file_type) if tabular else _document(filename, file_type)
    client = _client()
    request = Mock(return_value=_response([{
        "invoice_number": "000123",
        "total": "10.00",
        "line_items": [{
            "description": "Widget", "quantity": "1",
            "unit_price": "10.00", "amount": "10.00",
        }],
    }]))

    result = extract_document(document, client, request_fn=request)

    assert isinstance(result, InvoiceExtractionResult)
    assert result.document_id == document.document_id
    assert result.filename == filename
    assert result.file_type == file_type
    assert result.status == ProcessingStatus.SUCCESS
    assert result.invoice_count == 1
    assert result.invoices[0].invoice_number == "000123"
    assert result.invoices[0].total == Decimal("10.00")
    assert result.invoices[0].line_items[0].description == "Widget"
    if tabular:
        assert result.invoices[0].sources[0].sheet_name == "Invoices"
    else:
        assert result.invoices[0].sources[0].page_numbers == [1]
    client.models.count_tokens.assert_called_once()
    request.assert_called_once()
    assert request.call_args.kwargs["client"] is client


def test_multiple_invoices_in_one_document() -> None:
    result = extract_document(
        _document(), _client(),
        request_fn=Mock(return_value=_response([
            {"invoice_number": "INV-001"},
            {"invoice_number": "INV-002"},
        ])),
    )
    assert [invoice.invoice_number for invoice in result.invoices] == [
        "INV-001", "INV-002",
    ]


def test_multi_chunk_document_preserves_metrics_and_sources() -> None:
    metrics = [
        ExtractionMetrics(
            api_requests=1, successful_requests=1,
            input_tokens=10, output_tokens=5, total_tokens=15,
        ),
        ExtractionMetrics(
            api_requests=1, successful_requests=1,
            input_tokens=20, output_tokens=7, total_tokens=27,
        ),
    ]
    request = Mock(side_effect=[
        _response([{"invoice_number": "INV-001"}], metrics[0]),
        _response([{"invoice_number": "INV-002"}], metrics[1]),
    ])
    result = extract_document(
        _document(texts=("First invoice", "Second invoice")),
        _client(), max_pages=1, request_fn=request,
    )
    assert result.status == ProcessingStatus.SUCCESS
    assert result.invoice_count == 2
    assert result.invoices[0].sources[0].page_numbers == [1]
    assert result.invoices[1].sources[0].page_numbers == [2]
    assert result.metrics.api_requests == 2
    assert result.metrics.successful_requests == 2
    assert result.metrics.input_tokens == 30
    assert result.metrics.output_tokens == 12
    assert result.metrics.total_tokens == 42
    assert result.metrics.processing_time_seconds is not None
    assert request.call_count == 2


def test_mixed_batch_preserves_order_ids_and_client_reuse() -> None:
    documents = [
        _document("first.pdf", "pdf"),
        _document("photo.jpg", "jpeg", ("Invoice continued from previous page",)),
        _table("book.xlsx", "xlsx"),
        _table("records.csv", "csv"),
    ]
    client = _client()
    request = Mock(return_value=_response([{
        "invoice_number": "SHARED-001", "supplier_name": "Same supplier"
    }]))
    results = extract_documents(iter(documents), client, request_fn=request)

    assert [item.filename for item in results] == [item.filename for item in documents]
    assert [item.document_id for item in results] == [
        item.document_id for item in documents
    ]
    assert all(item.status == ProcessingStatus.SUCCESS for item in results)
    assert [item.invoice_count for item in results] == [1, 1, 1, 1]
    assert request.call_count == len(documents)
    assert client.models.count_tokens.call_count == len(documents)
    assert all(call.kwargs["client"] is client for call in request.call_args_list)


@pytest.mark.parametrize("tabular", [False, True])
def test_failed_task1_result_skips_gemini(tabular: bool) -> None:
    error = ProcessingError(
        error_code="PROCESSING_FAILED", stage="document_processing", message="Failed."
    )
    document = _table() if tabular else _document()
    document.status = ProcessingStatus.FAILED
    document.errors.append(error)
    client = _client()
    request = Mock()

    result = extract_document(document, client, request_fn=request)

    assert result.status == ProcessingStatus.FAILED
    assert result.invoices == []
    assert result.document_id == document.document_id
    assert result.errors[0] == error
    assert any(item.error_code == "TASK1_FAILED" for item in result.errors)
    assert result.metrics.api_requests == 0
    client.models.count_tokens.assert_not_called()
    request.assert_not_called()


def test_unusable_input_skips_gemini() -> None:
    client = _client()
    request = Mock()
    result = extract_document(
        _document(texts=("",)), client, request_fn=request
    )
    assert result.status == ProcessingStatus.FAILED
    assert result.errors[0].error_code == "NO_USABLE_CHUNKS"
    client.models.count_tokens.assert_not_called()
    request.assert_not_called()


def test_partial_task1_result_keeps_warnings_and_errors() -> None:
    document = _document(status=ProcessingStatus.PARTIAL_SUCCESS)
    document.warnings.append("Low image quality.")
    document.errors.append(ProcessingError(
        error_code="OCR_WARNING", stage="document_processing", message="Partial OCR."
    ))
    request = Mock(return_value=_response([{
        "invoice_number": "000123", "total": "unknown"
    }]))
    result = extract_document(document, _client(), request_fn=request)
    assert result.status == ProcessingStatus.PARTIAL_SUCCESS
    assert result.invoice_count == 1
    assert result.invoices[0].issues[0].field_name == "total"
    assert "Low image quality." in result.warnings
    assert result.errors[0].error_code == "OCR_WARNING"


def test_api_failure_does_not_interrupt_batch() -> None:
    failed = GeminiResponse(
        text=None,
        metrics=ExtractionMetrics(api_requests=1, failed_requests=1),
        error=ProcessingError(
            error_code="GEMINI_API_503", stage="ai_extraction", message="Unavailable."
        ),
    )
    request = Mock(side_effect=[failed, _response([{"invoice_number": "INV-002"}])])
    documents = [_document("first.pdf"), _document("second.pdf")]
    results = extract_documents(documents, _client(), request_fn=request)
    assert [item.status for item in results] == [
        ProcessingStatus.FAILED, ProcessingStatus.SUCCESS,
    ]
    assert results[0].errors[0].error_code == "GEMINI_API_503"
    assert results[0].metrics.api_requests == 1
    assert results[1].invoices[0].invoice_number == "INV-002"
    assert request.call_count == 2


def test_malformed_response_does_not_interrupt_batch() -> None:
    malformed = GeminiResponse(text='{"invoices": [', metrics=ExtractionMetrics(
        api_requests=1, successful_requests=1
    ))
    request = Mock(side_effect=[malformed, _response([{"invoice_number": "INV-002"}])])
    results = extract_documents(
        [_document("first.pdf"), _document("second.pdf")],
        _client(), request_fn=request,
    )
    assert results[0].status == ProcessingStatus.FAILED
    assert results[0].errors[0].error_code == "INVALID_GEMINI_JSON"
    assert results[1].status == ProcessingStatus.SUCCESS


def test_unexpected_document_error_is_sanitized_and_isolated() -> None:
    documents = [_document("first.pdf"), _document("second.pdf")]
    documents[0].warnings.append("Processing warning.")
    documents[0].errors.append(ProcessingError(
        error_code="SOURCE_ERROR", stage="document_processing", message="Source failed."
    ))
    expected = extract_document(
        documents[1], _client(),
        request_fn=Mock(return_value=_response([{"invoice_number": "INV-002"}])),
    )
    with patch(
        "app.ai_extraction.pipeline.extract_document",
        side_effect=[RuntimeError("SENSITIVE_API_KEY"), expected],
    ):
        results = extract_documents(documents, _client())
    assert len(results) == 2
    assert results[0].status == ProcessingStatus.FAILED
    assert results[0].document_id == documents[0].document_id
    assert results[0].warnings == ["Processing warning."]
    assert [error.error_code for error in results[0].errors] == [
        "SOURCE_ERROR", "DOCUMENT_EXTRACTION_ERROR",
    ]
    assert "SENSITIVE_API_KEY" not in results[0].errors[-1].message
    assert results[0].metrics.processing_time_seconds is not None
    assert results[1] is expected


def test_empty_batch_avoids_api_calls() -> None:
    client = _client()
    request = Mock()
    assert extract_documents([], client, request_fn=request) == []
    client.models.count_tokens.assert_not_called()
    request.assert_not_called()


def test_config_forwarded_to_existing_chunked_path() -> None:
    document = _table()
    client = _client()
    request = Mock()
    expected = InvoiceExtractionResult(
        document_id=document.document_id,
        filename=document.filename,
        file_type=document.file_type,
        status=ProcessingStatus.SUCCESS,
    )
    with patch(
        "app.ai_extraction.pipeline.extract_chunked_document",
        return_value=expected,
    ) as delegated:
        result = extract_document(
            document, client,
            max_pages=2, max_rows=3, max_chars=256, max_chunks=4,
            header_sheets={"Invoices"}, request_fn=request,
        )
    assert result is expected
    delegated.assert_called_once_with(
        document, client,
        max_pages=2, max_rows=3, max_chars=256, max_chunks=4,
        header_sheets={"Invoices"}, request_fn=request,
    )


def test_batch_forwards_configuration_to_each_document() -> None:
    documents = [_document("first.pdf"), _document("second.pdf")]
    client = _client()
    request = Mock()
    with patch(
        "app.ai_extraction.pipeline.extract_document",
        side_effect=lambda document, *_args, **_kwargs: InvoiceExtractionResult(
            document_id=document.document_id,
            filename=document.filename,
            status=ProcessingStatus.SUCCESS,
        ),
    ) as delegated:
        results = extract_documents(
            documents, client, max_pages=1, max_chunks=2,
            request_fn=request,
        )
    assert len(results) == 2
    assert delegated.call_count == 2
    assert all(call.kwargs["max_pages"] == 1 for call in delegated.call_args_list)
    assert all(call.kwargs["max_chunks"] == 2 for call in delegated.call_args_list)
    assert all(call.kwargs["request_fn"] is request for call in delegated.call_args_list)


def test_missing_provider_token_metrics_stay_null() -> None:
    result = extract_document(
        _document(), _client(),
        request_fn=Mock(return_value=_response([{"invoice_number": "INV-001"}])),
    )
    assert result.metrics.api_requests == 1
    assert result.metrics.input_tokens is None
    assert result.metrics.output_tokens is None
    assert result.metrics.total_tokens is None


def test_real_task1_pdf_csv_batch_flows_directly_into_task2() -> None:
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), "Invoice Number INV-001", fontsize=12)
        pdf_content = pdf.tobytes()
    processed = process_batch({
        "invoice.pdf": pdf_content,
        "records.csv": b"ID,Amount\n000123,10.00\n",
    })
    assert all(item.status == ProcessingStatus.SUCCESS for item in processed.documents)
    request = Mock(side_effect=[
        _response([{"invoice_number": "INV-001"}]),
        _response([{"invoice_number": "000123"}]),
    ])
    results = extract_documents(processed.documents, _client(), request_fn=request)
    assert [item.document_id for item in results] == [
        item.document_id for item in processed.documents
    ]
    assert [item.file_type for item in results] == ["pdf", "csv"]
    assert [item.invoices[0].invoice_number for item in results] == [
        "INV-001", "000123",
    ]
    assert results[0].invoices[0].sources[0].page_numbers == [1]
    assert results[1].invoices[0].sources[0].sheet_name == "records"
    assert request.call_count == 2
