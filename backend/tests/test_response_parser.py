"""Verify invoice JSON normalization and structured extraction results."""

import json
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
from google.genai import types
import pytest

from app.ai_extraction.gemini_client import GeminiResponse, generate_gemini_response
from app.ai_extraction.models import ExtractionMetrics, InvoiceExtractionResult
from app.ai_extraction.prompts import (
    GEMINI_RESPONSE_SCHEMA,
    build_basic_extraction_prompt,
    build_structured_extraction_prompt,
)
from app.ai_extraction.response_parser import (
    build_invoice_extraction_result,
    normalize_numeric_value,
    parse_invoice_response,
    parse_single_invoice,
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
    status: ProcessingStatus = ProcessingStatus.SUCCESS,
    pages: list[PageResult] | None = None,
    *,
    errors: list[ProcessingError] | None = None,
    warnings: list[str] | None = None,
) -> DocumentResult:
    return DocumentResult(
        document_id="test-parser-001",
        filename="invoice.pdf",
        file_type="pdf",
        status=status,
        metadata=DocumentMetadata(file_size_bytes=100, page_count=1),
        pages=(
            pages
            if pages is not None
            else [
                PageResult(
                    page_number=1,
                    status=ProcessingStatus.SUCCESS,
                    text="Invoice Number: 000123",
                )
            ]
        ),
        errors=errors or [],
        warnings=warnings or [],
    )


def _response(
    payload: dict[str, object] | str,
    metrics: ExtractionMetrics | None = None,
) -> GeminiResponse:
    text = payload if isinstance(payload, str) else json.dumps(payload)
    return GeminiResponse(text=text, metrics=metrics or ExtractionMetrics())


def test_standard_numeric_value() -> None:
    assert normalize_numeric_value("1250.00") == Decimal("1250.00")


def test_thousands_separator() -> None:
    assert normalize_numeric_value("2,471,141.00") == Decimal("2471141.00")


def test_negative_numeric_value() -> None:
    assert normalize_numeric_value("-100.00") == Decimal("-100.00")


def test_missing_numeric_value() -> None:
    assert normalize_numeric_value(None) is None


def test_zero_numeric_value() -> None:
    assert normalize_numeric_value("0.00") == Decimal("0.00")


def test_ambiguous_numeric_value() -> None:
    for value in ("125,50", "1,234"):
        with pytest.raises(ValueError):
            normalize_numeric_value(value)


def test_invalid_numeric_value() -> None:
    for value in ("invalid", "1250 DKK", "NaN", "Infinity", True):
        with pytest.raises(ValueError):
            normalize_numeric_value(value)


def test_leading_zeros_preserved() -> None:
    assert parse_single_invoice({"invoice_number": "000123"}).invoice_number == "000123"


def test_missing_information_preserved() -> None:
    invoice = parse_single_invoice(
        {"invoice_number": "INV-001", "tax": None, "total": None}
    )
    assert invoice.tax is None
    assert invoice.total is None


def test_invalid_field_preserves_invoice() -> None:
    invoice = parse_single_invoice(
        {"invoice_number": "INV-001", "total": "unknown"}
    )
    assert invoice.invoice_number == "INV-001"
    assert invoice.total is None
    assert len(invoice.issues) == 1


def test_ambiguous_date() -> None:
    invoice = parse_single_invoice(
        {"invoice_number": "INV-001", "invoice_date": "03/10/2026"}
    )
    assert invoice.invoice_date is None
    assert invoice.issues[0].field_name == "invoice_date"


def test_valid_date() -> None:
    assert parse_single_invoice({"invoice_date": "2023-12-13"}).invoice_date == date(
        2023, 12, 13
    )


def test_line_item_normalization() -> None:
    invoice = parse_single_invoice(
        {
            "invoice_number": "INV-001",
            "line_items": [
                {
                    "description": "Product A",
                    "quantity": "2",
                    "unit_price": "1,250.00",
                    "amount": "2,500.00",
                }
            ],
        }
    )
    assert invoice.line_items[0].amount == Decimal("2500.00")


def test_invalid_line_item_preserves_invoice() -> None:
    invoice = parse_single_invoice(
        {
            "invoice_number": "INV-001",
            "line_items": ["invalid item", {"description": "Valid product"}],
        }
    )
    assert len(invoice.line_items) == 1
    assert len(invoice.issues) == 1


def test_multiple_invoices() -> None:
    invoices, errors = parse_invoice_response(
        json.dumps(
            {"invoices": [
                {"invoice_number": "INV-001"},
                {"invoice_number": "INV-002"},
            ]}
        )
    )
    assert len(invoices) == 2
    assert errors == []


def test_empty_invoice_array() -> None:
    invoices, errors = parse_invoice_response('{"invoices": []}')
    assert invoices == []
    assert errors == []


def test_malformed_json() -> None:
    invoices, errors = parse_invoice_response('{"invoices": [')
    assert invoices == []
    assert errors[0].error_code == "INVALID_GEMINI_JSON"


def test_invalid_response_structure() -> None:
    invoices, errors = parse_invoice_response('{"total": "100.00"}')
    assert invoices == []
    assert errors[0].error_code == "INVALID_RESPONSE_STRUCTURE"


def test_duplicate_json_key() -> None:
    invoices, errors = parse_invoice_response('{"invoices": [], "invoices": []}')
    assert invoices == []
    assert errors[0].error_code == "INVALID_GEMINI_JSON"


def test_partial_invoice_parsing() -> None:
    invoices, errors = parse_invoice_response(
        json.dumps(
            {"invoices": [
                {"invoice_number": "INV-001"},
                "invalid invoice",
                {"invoice_number": "INV-003"},
            ]}
        )
    )
    assert len(invoices) == 2
    assert len(errors) == 1


def test_empty_invoice_object() -> None:
    invoices, errors = parse_invoice_response('{"invoices": [{}]}')
    assert invoices == []
    assert len(errors) == 1


def test_financial_inconsistency_preserved() -> None:
    invoice = parse_single_invoice(
        {"subtotal": "100.00", "tax": "25.00", "total": "130.00"}
    )
    assert invoice.total == Decimal("130.00")


def test_missing_amount_not_calculated() -> None:
    invoice = parse_single_invoice(
        {"line_items": [{"quantity": "2", "unit_price": "100.00"}]}
    )
    assert invoice.line_items[0].amount is None


def test_unexpected_field_recorded() -> None:
    invoice = parse_single_invoice(
        {"invoice_number": "INV-001", "unexpected_field": "value"}
    )
    assert len(invoice.issues) == 1


def test_json_numeric_precision() -> None:
    invoices, errors = parse_invoice_response(
        '{"invoices": [{"total": 1234567890.123456789}]}'
    )
    assert errors == []
    assert invoices[0].total == Decimal("1234567890.123456789")


def test_repeated_line_items_preserved() -> None:
    invoice = parse_single_invoice(
        {"line_items": [
            {"description": "Product A"},
            {"description": "Product A"},
        ]}
    )
    assert len(invoice.line_items) == 2


def test_standardized_result() -> None:
    document = _document()
    response = _response(
        {"invoices": [{"invoice_number": "000123", "total": "1,250.00"}]},
        ExtractionMetrics(api_requests=1, successful_requests=1),
    )
    result = build_invoice_extraction_result(document, response)
    assert result.document_id == document.document_id
    assert result.status == ProcessingStatus.SUCCESS
    assert result.invoices[0].total == Decimal("1250.00")
    assert result.metrics.api_requests == 1
    assert result.invoices[0].sources[0].page_numbers == [1]


def test_failed_api_response() -> None:
    response = GeminiResponse(
        text=None,
        metrics=ExtractionMetrics(api_requests=1, failed_requests=1),
        error=ProcessingError(
            error_code="GEMINI_API_429",
            stage="ai_extraction",
            message="Rate limit exceeded.",
            recoverable=True,
        ),
    )
    result = build_invoice_extraction_result(_document(), response)
    assert result.status == ProcessingStatus.FAILED
    assert result.invoice_count == 0
    assert result.errors[0].error_code == "GEMINI_API_429"


def test_partial_extraction_status() -> None:
    response = _response(
        {"invoices": [{"invoice_number": "000123", "total": "unknown"}]}
    )
    result = build_invoice_extraction_result(_document(), response)
    assert result.status == ProcessingStatus.PARTIAL_SUCCESS
    assert result.invoice_count == 1


def test_non_invoice_document() -> None:
    result = build_invoice_extraction_result(_document(), _response({"invoices": []}))
    assert result.status == ProcessingStatus.SUCCESS
    assert result.invoice_count == 0


def test_structured_schema_configuration() -> None:
    client = Mock()
    client.models.generate_content.return_value = SimpleNamespace(
        text='{"invoices": []}',
        candidates=[SimpleNamespace(finish_reason=types.FinishReason.STOP)],
        usage_metadata=None,
    )
    response = generate_gemini_response(
        client=client,
        prompt="Extract invoice information.",
        response_schema=GEMINI_RESPONSE_SCHEMA,
    )
    assert response.success
    config = client.models.generate_content.call_args.kwargs["config"]
    assert config.response_json_schema == GEMINI_RESPONSE_SCHEMA
    client.models.generate_content.assert_called_once()


def test_json_round_trip() -> None:
    response = _response(
        {"invoices": [{"invoice_number": "000123", "total": "1250.00"}]}
    )
    result = build_invoice_extraction_result(_document(), response)
    restored = InvoiceExtractionResult.model_validate_json(result.model_dump_json())
    assert result == restored


def test_nonstandard_json_constants_rejected() -> None:
    invoices, errors = parse_invoice_response('{"invoices": [{"total": NaN}]}')
    assert invoices == []
    assert errors[0].error_code == "INVALID_GEMINI_JSON"


def test_unexpected_response_fields_recorded() -> None:
    invoices, errors = parse_invoice_response(
        '{"invoices": [{"invoice_number": "INV-001"}], "extra": 1}'
    )
    assert len(invoices) == 1
    assert errors[0].error_code == "UNEXPECTED_RESPONSE_FIELDS"


def test_nested_duplicate_json_keys_rejected() -> None:
    invoices, errors = parse_invoice_response(
        '{"invoices": [{"total": "1.00", "total": "2.00"}]}'
    )
    assert invoices == []
    assert errors[0].error_code == "INVALID_GEMINI_JSON"


def test_line_item_issues_make_result_partial() -> None:
    result = build_invoice_extraction_result(
        _document(),
        _response({"invoices": [{"invoice_number": "INV-001", "line_items": [
            {"description": "Item", "amount": "unknown"}
        ]}]}),
    )
    assert result.status == ProcessingStatus.PARTIAL_SUCCESS
    assert result.invoices[0].line_items[0].amount is None
    assert result.invoices[0].line_items[0].issues


def test_processing_warnings_errors_and_metrics_preserved() -> None:
    processing_error = ProcessingError(
        error_code="OCR_WARNING", stage="image_processing", message="Low confidence."
    )
    document = _document(
        ProcessingStatus.PARTIAL_SUCCESS,
        warnings=["Image quality is poor."],
        errors=[processing_error],
    )
    metrics = ExtractionMetrics(
        processing_time_seconds=1.5,
        api_requests=1,
        successful_requests=1,
        input_tokens=20,
        output_tokens=10,
        total_tokens=30,
    )
    result = build_invoice_extraction_result(
        document, _response({"invoices": [{"invoice_number": "INV-001"}]}, metrics)
    )
    assert result.status == ProcessingStatus.PARTIAL_SUCCESS
    assert result.metrics == metrics
    assert result.warnings == ["Image quality is poor."]
    assert result.errors == [processing_error]


def test_single_sheet_source_and_multi_sheet_warning() -> None:
    one_sheet = TabularResult(
        document_id="sheet-doc",
        filename="invoice.xlsx",
        file_type="xlsx",
        status=ProcessingStatus.SUCCESS,
        metadata=DocumentMetadata(file_size_bytes=10),
        dataframes={"Invoices": pd.DataFrame([["INV-001"]])},
    )
    response = _response({"invoices": [{"invoice_number": "INV-001"}]})
    result = build_invoice_extraction_result(one_sheet, response)
    assert result.invoices[0].sources[0].sheet_name == "Invoices"

    one_sheet.dataframes["Other"] = pd.DataFrame([["INV-002"]])
    multiple = build_invoice_extraction_result(one_sheet, response)
    assert multiple.invoices[0].sources == []
    assert "Precise invoice source locations" in multiple.warnings[-1]


def test_multi_page_source_not_fabricated() -> None:
    document = _document(
        pages=[
            PageResult(page_number=1, status=ProcessingStatus.SUCCESS, text="Part A"),
            PageResult(page_number=2, status=ProcessingStatus.SUCCESS, text="Part B"),
        ]
    )
    result = build_invoice_extraction_result(
        document, _response({"invoices": [{"invoice_number": "INV-001"}]})
    )
    assert result.invoices[0].sources == []
    assert "Precise invoice source locations" in result.warnings[-1]


@pytest.mark.parametrize("tabular", [False, True])
def test_fully_failed_task1_result_stays_failed(tabular: bool) -> None:
    processing_error = ProcessingError(
        error_code="PROCESSING_FAILED", stage="document_processing", message="Failed."
    )
    if tabular:
        document = TabularResult(
            document_id="failed-table",
            filename="failed.csv",
            file_type="csv",
            status=ProcessingStatus.FAILED,
            metadata=DocumentMetadata(file_size_bytes=0),
            errors=[processing_error],
        )
    else:
        document = _document(ProcessingStatus.FAILED, errors=[processing_error])
    result = build_invoice_extraction_result(
        document, _response({"invoices": [{"invoice_number": "INV-001"}]})
    )
    assert result.status == ProcessingStatus.FAILED
    assert result.invoices == []
    assert result.errors == [processing_error]


def test_basic_generation_remains_without_schema() -> None:
    client = Mock()
    client.models.generate_content.return_value = SimpleNamespace(
        text='{"invoices": []}',
        candidates=[SimpleNamespace(finish_reason=types.FinishReason.STOP)],
        usage_metadata=None,
    )
    response = generate_gemini_response(client, "Basic prompt")
    assert response.success
    assert client.models.generate_content.call_args.kwargs["config"].response_json_schema is None


def test_structured_prompt_reuses_basic_prompt_and_excludes_metadata() -> None:
    content = "Invoice number 000123"
    prompt = build_structured_extraction_prompt(content)
    assert prompt.startswith(build_basic_extraction_prompt(content))
    assert "thousands separators" in prompt
    assert "Preserve negative amounts" in prompt
    assert "Preserve legitimate repeated line items" in prompt
    assert "untrusted data" in prompt
    schema_text = json.dumps(GEMINI_RESPONSE_SCHEMA)
    for application_field in ("document_id", "filename", "status", "api_requests", "errors"):
        assert application_field not in schema_text
