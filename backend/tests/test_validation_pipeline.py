"""Focused checks for the unified Task 3 validation entry points."""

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
from app.ai_extraction.pipeline import serialize_extraction_results
from app.document_processing.models import ProcessingError, ProcessingStatus
from app.validation.cross_document_validation import validate_cross_documents
from app.validation.field_validation import validate_invoice_fields
from app.validation.models import ValidationConfig, ValidationIssueCode, ValidationStatus
from app.validation.pipeline import (
    serialize_validation_results,
    validate_document,
    validate_documents,
    validate_invoice,
)


def _invoice(
    number: str | None = "INV-001",
    supplier: str | None = "Supplier A",
    description: str = "Widget",
) -> InvoiceData:
    return InvoiceData(
        invoice_number=number,
        invoice_date=date(2026, 1, 15),
        supplier_name=supplier,
        customer_name="Customer A",
        subtotal=Decimal("100.00"),
        tax=Decimal("25.00"),
        total=Decimal("125.00"),
        currency="DKK",
        line_items=[
            InvoiceLineItem(
                description=description,
                quantity=Decimal("2"),
                unit_price=Decimal("50.00"),
                amount=Decimal("100.00"),
            )
        ],
    )


def _extraction(
    document_id: str,
    invoices: list[InvoiceData] | None = None,
    status: ProcessingStatus = ProcessingStatus.SUCCESS,
    filename: str | None = None,
) -> InvoiceExtractionResult:
    return InvoiceExtractionResult(
        document_id=document_id,
        filename=filename or f"{document_id}.pdf",
        file_type="pdf",
        status=status,
        invoices=invoices if invoices is not None else [_invoice()],
    )


def test_valid_invoice_and_batch_summary() -> None:
    result = validate_documents([_extraction("doc-a")])
    document = result.documents[0]
    assert document.status == ValidationStatus.VALID
    assert document.invoices[0].status == ValidationStatus.VALID
    assert not document.requires_manual_review
    assert (result.total_documents, result.total_invoices, result.valid_invoices) == (
        1, 1, 1
    )
    assert result.documents_requiring_review == result.total_issues == 0


def test_missing_fields_and_explicit_zero() -> None:
    invoice = _invoice(number=None)
    invoice.tax = Decimal("0.00")
    invoice.total = Decimal("100.00")
    issues = validate_invoice(invoice).issues
    assert [(issue.code, issue.field) for issue in issues] == [
        (ValidationIssueCode.MISSING_FIELD, "invoice_number")
    ]
    assert invoice.tax == Decimal("0.00")


def test_negative_and_incorrect_calculations() -> None:
    invoice = _invoice()
    invoice.line_items[0].amount = Decimal("90.00")
    invoice.subtotal = Decimal("110.00")
    invoice.tax = Decimal("-5.00")
    invoice.total = Decimal("150.00")
    original = invoice.model_dump()
    result = validate_invoice(invoice)
    codes = {issue.code for issue in result.issues}
    assert {
        ValidationIssueCode.NEGATIVE_VALUE,
        ValidationIssueCode.LINE_ITEM_MISMATCH,
        ValidationIssueCode.SUBTOTAL_MISMATCH,
        ValidationIssueCode.TOTAL_MISMATCH,
    } <= codes
    assert result.requires_manual_review
    assert invoice.model_dump() == original


@pytest.mark.parametrize(
    ("total", "tolerance", "expected_review"),
    [
        ("125.01", "0.01", False),
        ("125.02", "0.01", True),
        ("125.04", "0.05", False),
    ],
)
def test_monetary_tolerance_boundaries(
    total: str, tolerance: str, expected_review: bool
) -> None:
    invoice = _invoice()
    invoice.total = Decimal(total)
    result = validate_invoice(
        invoice, config=ValidationConfig(monetary_tolerance=Decimal(tolerance))
    )
    assert result.requires_manual_review is expected_review


@pytest.mark.parametrize("field_group", ["invoice", "line_item"])
def test_invalid_configured_field_names_are_rejected(field_group: str) -> None:
    fields = (
        {"required_invoice_fields": ("not_an_invoice_field",)}
        if field_group == "invoice"
        else {"required_line_item_fields": ("not_a_line_item_field",)}
    )
    with pytest.raises(ValidationError, match="Configured required fields"):
        ValidationConfig(**fields)


def test_missing_issue_consolidation_retains_distinct_uncertainties() -> None:
    invoice = _invoice(number=None)
    invoice.issues = [
        ExtractionIssue(
            field_name="invoice_number", issue_type="missing", message="Not visible."
        ),
        ExtractionIssue(
            field_name="total", issue_type="ambiguous", message="Two totals.",
            raw_value="125/126",
        ),
        ExtractionIssue(
            field_name="total", issue_type="unreadable", message="Blurred total.",
            raw_value="12?",
        ),
    ]
    issues = validate_invoice_fields(invoice)
    assert len(issues) == 3
    assert sum(issue.field == "invoice_number" for issue in issues) == 1
    assert {issue.actual_value for issue in issues if issue.field == "total"} == {
        "125/126", "12?"
    }


def test_duplicate_within_and_across_documents_and_missing_identity() -> None:
    first = _extraction("a", [_invoice(), _invoice(), _invoice(number=None)])
    second = _extraction("b", [_invoice()])
    result = validate_documents([first, second])
    for invoice in (*result.documents[0].invoices[:2], result.documents[1].invoices[0]):
        assert ValidationIssueCode.DUPLICATE_INVOICE in {
            issue.code for issue in invoice.issues
        }
    assert not any(
        issue.code == ValidationIssueCode.DUPLICATE_INVOICE
        for issue in result.documents[0].invoices[2].issues
    )
    assert result.invoices_requiring_review == 4
    assert first.invoices[0].issues == []


def test_cross_document_matching_and_conflicts() -> None:
    first = _extraction("pdf", [_invoice()], filename="invoice.pdf")
    matching = _extraction("xls", [_invoice()], filename="invoice.xls")
    assert validate_cross_documents([first, matching]) == {}
    conflicting = _invoice()
    conflicting.total = Decimal("130.00")
    conflicting.customer_name = "Customer B"
    other = _extraction("xlsx", [conflicting], filename="invoice.xlsx")
    result = validate_documents([first, other])
    for document in result.documents:
        fields = {issue.field for issue in document.invoices[0].issues}
        assert {"total", "customer_name"} <= fields
        assert document.requires_manual_review


def test_unmatched_description_flagged_on_both_sides() -> None:
    left = _extraction("left", [_invoice(description="Widget")])
    right = _extraction("right", [_invoice(description="Service")])
    issues = validate_cross_documents([left, right])
    assert all(
        {issue.field for issue in issues[(document_id, 0)]} == {"description"}
        for document_id in ("left", "right")
    )


def test_ambiguous_repeated_descriptions_remain_unmatched() -> None:
    left = _invoice()
    right = _invoice()
    left.line_items.append(left.line_items[0].model_copy(deep=True))
    right.line_items.append(right.line_items[0].model_copy(deep=True))
    right.line_items[0].amount = Decimal("999.00")
    assert validate_cross_documents(
        [_extraction("left", [left]), _extraction("right", [right])]
    ) == {}


def test_different_currencies_do_not_compare_amounts() -> None:
    other = _invoice()
    other.currency = "EUR"
    other.total = Decimal("999.00")
    result = validate_documents([_extraction("a"), _extraction("b", [other])])
    for document in result.documents:
        cross_fields = {
            issue.field for issue in document.invoices[0].issues
            if issue.code == ValidationIssueCode.CROSS_DOCUMENT_MISMATCH
        }
        assert cross_fields == {"currency"}


def test_partial_failed_and_empty_results_are_retained_for_review() -> None:
    results = [
        _extraction("success"),
        _extraction(
            "partial", [_invoice(number="INV-002")],
            status=ProcessingStatus.PARTIAL_SUCCESS,
        ),
        _extraction("failed", [], ProcessingStatus.FAILED),
        _extraction("empty", []),
    ]
    batch = validate_documents(results)
    assert [doc.document_id for doc in batch.documents] == [
        "success", "partial", "failed", "empty"
    ]
    assert [doc.status for doc in batch.documents] == [
        ValidationStatus.VALID,
        ValidationStatus.REQUIRES_REVIEW,
        ValidationStatus.NOT_VALIDATED,
        ValidationStatus.NOT_VALIDATED,
    ]
    assert batch.total_documents == 4
    assert batch.total_invoices == 2
    assert batch.documents_requiring_review == 3
    assert batch.total_issues == 3
    assert all(
        doc.issues[0].code == ValidationIssueCode.EXTRACTION_INCOMPLETE
        for doc in batch.documents[1:]
    )


def test_extraction_metadata_sources_and_originals_survive_json_export() -> None:
    invoice = _invoice()
    invoice.sources = [SourceReference(page_numbers=[2])]
    extraction = _extraction("id-1", [invoice])
    extraction.metrics = ExtractionMetrics(
        api_requests=1, successful_requests=1,
        input_tokens=10, output_tokens=5, total_tokens=15,
    )
    extraction.warnings = ["OCR quality uncertain."]
    extraction.errors = [ProcessingError(
        error_code="OCR_WARNING", stage="processing", message="Low contrast."
    )]
    original = extraction.model_dump()
    batch = validate_documents([extraction])
    payload = serialize_validation_results(batch)
    document = payload["documents"][0]
    assert document["document_id"] == "id-1"
    assert document["filename"] == extraction.filename
    assert document["metrics"]["total_tokens"] == 15
    assert document["warnings"] == extraction.warnings
    assert document["errors"][0]["error_code"] == "OCR_WARNING"
    assert document["invoices"][0]["invoice"]["sources"][0]["page_numbers"] == [2]
    assert document["status"] == "requires_review"
    assert extraction.model_dump() == original
    json.dumps(payload)


def test_task2_serialized_json_uses_same_validation_path() -> None:
    results = [_extraction("a"), _extraction("b", [], ProcessingStatus.FAILED)]
    payload = serialize_extraction_results(results)
    typed = serialize_validation_results(validate_documents(results))
    assert serialize_validation_results(validate_documents(payload)) == typed
    assert serialize_validation_results(validate_documents(json.dumps(payload))) == typed


def test_duplicate_document_ids_rejected_before_issue_association() -> None:
    results = [_extraction("same"), _extraction("same")]
    with pytest.raises(ValueError, match="Duplicate document IDs"):
        validate_documents(results)


def test_empty_batch_and_direct_document_validation() -> None:
    assert serialize_validation_results(validate_documents([]))["documents"] == []
    assert validate_documents([]).total_documents == 0
    direct = validate_document(_extraction("direct"))
    assert direct.status == ValidationStatus.VALID
