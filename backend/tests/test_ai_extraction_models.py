"""Verify the standardized invoice contracts migrated from Colab."""

import json
from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.ai_extraction.models import (
    ExtractionIssue,
    ExtractionMetrics,
    InvoiceData,
    InvoiceExtractionResult,
    InvoiceLineItem,
    SourceReference,
)
from app.document_processing.models import ProcessingError, ProcessingStatus


def test_complete_invoice() -> None:
    invoice = InvoiceData(
        invoice_number="INV-001",
        invoice_date="2026-11-28",
        supplier_name="ABC Ltd",
        customer_name="XYZ Ltd",
        subtotal="100.00",
        tax="25.00",
        total="125.00",
        currency="DKK",
    )
    assert invoice.invoice_number == "INV-001"
    assert invoice.invoice_date == date(2026, 11, 28)
    assert invoice.total == Decimal("125.00")


def test_missing_invoice_fields() -> None:
    invoice = InvoiceData()
    assert invoice.invoice_number is None
    assert invoice.invoice_date is None
    assert invoice.supplier_name is None
    assert invoice.customer_name is None
    assert invoice.subtotal is None
    assert invoice.tax is None
    assert invoice.total is None
    assert invoice.currency is None
    assert invoice.line_items == []


def test_leading_zeros_preserved() -> None:
    assert InvoiceData(invoice_number="000123").invoice_number == "000123"


def test_numeric_invoice_number_rejected() -> None:
    with pytest.raises(ValidationError):
        InvoiceData(invoice_number=123)


def test_decimal_precision() -> None:
    invoice = InvoiceData(total="1234567890.123456789")
    serialized = json.loads(invoice.model_dump_json())
    assert serialized["total"] == "1234567890.123456789"


def test_zero_tax_distinguished_from_missing() -> None:
    assert InvoiceData().tax is None
    assert InvoiceData(tax="0.00").tax == Decimal("0.00")


def test_invalid_numeric_value() -> None:
    with pytest.raises(ValidationError):
        InvoiceData(total="invalid")


def test_non_finite_numeric_values() -> None:
    for value in ("NaN", "Infinity", "-Infinity"):
        with pytest.raises(ValidationError):
            InvoiceData(total=value)


def test_non_finite_decimal_instances_rejected() -> None:
    for value in (
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
        float("inf"),
    ):
        with pytest.raises(ValidationError):
            InvoiceData(total=value)


def test_boolean_numeric_value_rejected() -> None:
    with pytest.raises(ValidationError):
        InvoiceData(total=True)


def test_invalid_date() -> None:
    with pytest.raises(ValidationError):
        InvoiceData(invoice_date="2026-02-30")


def test_ambiguous_date_rejected() -> None:
    with pytest.raises(ValidationError):
        InvoiceData(invoice_date="03/10/2026")


def test_numeric_date_rejected() -> None:
    with pytest.raises(ValidationError):
        InvoiceData(invoice_date=1234567890)


def test_unknown_field_rejected() -> None:
    with pytest.raises(ValidationError):
        InvoiceData(invoice_number="INV-001", unexpected_field="invalid")


def test_page_source_reference() -> None:
    assert SourceReference(page_numbers=[1, 2, 3]).page_numbers == [1, 2, 3]


def test_invalid_page_number() -> None:
    with pytest.raises(ValidationError):
        SourceReference(page_numbers=[0])


def test_tabular_source_reference() -> None:
    source = SourceReference(sheet_name="Invoices", row_start=2, row_end=10)
    assert source.row_start == 2
    assert source.row_end == 10


def test_invalid_row_boundaries() -> None:
    with pytest.raises(ValidationError):
        SourceReference(sheet_name="Invoices", row_start=10, row_end=2)


def test_incomplete_row_reference() -> None:
    with pytest.raises(ValidationError):
        SourceReference(sheet_name="Invoices", row_start=2)


def test_mixed_source_reference_rejected() -> None:
    with pytest.raises(ValidationError):
        SourceReference(page_numbers=[1], sheet_name="Invoices")


def test_empty_source_reference_rejected() -> None:
    with pytest.raises(ValidationError):
        SourceReference()


def test_extraction_issue() -> None:
    for issue_type in ("missing", "ambiguous", "unreadable", "conflicting"):
        issue = ExtractionIssue(
            field_name="invoice_date",
            issue_type=issue_type,
            message="Unknown date format.",
            raw_value="03/10/2026",
        )
        assert issue.issue_type == issue_type
        assert issue.raw_value == "03/10/2026"


def test_multiple_invoices() -> None:
    result = InvoiceExtractionResult(
        document_id="doc-001",
        filename="invoices.pdf",
        file_type="pdf",
        status=ProcessingStatus.SUCCESS,
        invoices=[
            InvoiceData(invoice_number="INV-001"),
            InvoiceData(invoice_number="INV-002"),
        ],
    )
    assert result.invoice_count == 2


def test_no_invoices() -> None:
    result = InvoiceExtractionResult(
        document_id="doc-002",
        filename="non-invoice.pdf",
        status=ProcessingStatus.SUCCESS,
    )
    assert result.invoice_count == 0
    assert result.invoices == []


def test_independent_default_lists() -> None:
    first = InvoiceData()
    second = InvoiceData()
    first.line_items.append(InvoiceLineItem(description="Product A"))
    assert len(first.line_items) == 1
    assert len(second.line_items) == 0


def test_independent_default_metrics() -> None:
    first = InvoiceExtractionResult(
        document_id="doc-001", filename="first.pdf", status=ProcessingStatus.SUCCESS
    )
    second = InvoiceExtractionResult(
        document_id="doc-002", filename="second.pdf", status=ProcessingStatus.SUCCESS
    )
    first.metrics.api_requests = 1
    assert second.metrics.api_requests == 0


def test_inconsistent_financial_values_preserved() -> None:
    invoice = InvoiceData(subtotal="100.00", tax="25.00", total="130.00")
    assert invoice.total == Decimal("130.00")


def test_negative_amount_preserved() -> None:
    assert InvoiceData(total="-100.00").total == Decimal("-100.00")


def test_missing_line_item_amount_not_calculated() -> None:
    item = InvoiceLineItem(
        description="Product A", quantity="2", unit_price="50.00"
    )
    assert item.amount is None


def test_repeated_line_items_preserved() -> None:
    invoice = InvoiceData(
        line_items=[
            InvoiceLineItem(description="Product A"),
            InvoiceLineItem(description="Product A"),
        ]
    )
    assert len(invoice.line_items) == 2


def test_invalid_metrics_rejected() -> None:
    with pytest.raises(ValidationError):
        ExtractionMetrics(api_requests=-1)


def test_unavailable_token_metrics() -> None:
    metrics = ExtractionMetrics()
    assert metrics.input_tokens is None
    assert metrics.output_tokens is None
    assert metrics.total_tokens is None


def test_failed_extraction_result() -> None:
    result = InvoiceExtractionResult(
        document_id="doc-003",
        filename="invoice.pdf",
        status=ProcessingStatus.FAILED,
        errors=[
            ProcessingError(
                error_code="AI_REQUEST_FAILED",
                stage="ai_extraction",
                message="Request failed.",
                recoverable=True,
            )
        ],
    )
    assert result.status == ProcessingStatus.FAILED
    assert len(result.errors) == 1
    assert result.invoice_count == 0


def test_json_round_trip() -> None:
    original = InvoiceExtractionResult(
        document_id="doc-001",
        filename="invoice.pdf",
        status=ProcessingStatus.SUCCESS,
        invoices=[
            InvoiceData(
                invoice_number="000123",
                invoice_date="2026-11-28",
                total="1250.00",
                sources=[SourceReference(page_numbers=[1, 2])],
            )
        ],
    )
    restored = InvoiceExtractionResult.model_validate_json(
        original.model_dump_json()
    )
    assert original == restored


def test_assignment_validation() -> None:
    invoice = InvoiceData(total="100.00")
    with pytest.raises(ValidationError):
        invoice.total = "invalid"
