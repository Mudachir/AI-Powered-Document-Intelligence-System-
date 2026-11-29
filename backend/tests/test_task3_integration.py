"""Exercise real document processing through mocked extraction and validation."""

import json
from datetime import date
from decimal import Decimal
from io import BytesIO
from unittest.mock import Mock

import pandas as pd
import pymupdf
import pytest
import xlwt

from app.ai_extraction.gemini_client import GeminiResponse
from app.ai_extraction.models import ExtractionMetrics
from app.ai_extraction.pipeline import extract_documents, serialize_extraction_results
from app.document_processing.models import ProcessingStatus
from app.document_processing.pipeline import process_batch
from app.validation.models import ValidationIssueCode, ValidationStatus
from app.validation.pipeline import serialize_validation_results, validate_documents


def _pdf_bytes(page_count: int = 1) -> bytes:
    with pymupdf.open() as pdf:
        for index in range(page_count):
            page = pdf.new_page()
            page.insert_text(
                (72, 72),
                f"Synthetic invoice page {index + 1}: supplier and total information.",
            )
        return pdf.tobytes()


def _tabular_bytes() -> tuple[bytes, bytes, bytes]:
    rows = [["invoice_number", "amount"], ["INV-001", "125.00"]]
    csv_content = b"invoice_number,amount\nINV-001,125.00\n"
    with BytesIO() as buffer:
        with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
            pd.DataFrame(rows).to_excel(
                writer, index=False, header=False, sheet_name="Invoices"
            )
        xlsx_content = buffer.getvalue()
    workbook = xlwt.Workbook()
    sheet = workbook.add_sheet("Invoices")
    for row_index, row in enumerate(rows):
        for column_index, value in enumerate(row):
            sheet.write(row_index, column_index, value)
    with BytesIO() as buffer:
        workbook.save(buffer)
        xls_content = buffer.getvalue()
    return csv_content, xls_content, xlsx_content


def _invoice_payload(number: str | None = "INV-001", **changes: object) -> dict:
    invoice = {
        "invoice_number": number,
        "invoice_date": "2026-01-15",
        "supplier_name": "Supplier A",
        "customer_name": "Customer A",
        "subtotal": "100.00",
        "tax": "25.00",
        "total": "125.00",
        "currency": "DKK",
        "line_items": [
            {"description": "Widget", "quantity": "2", "unit_price": "50.00", "amount": "100.00"}
        ],
    }
    invoice.update(changes)
    return invoice


def _response(invoices: list[dict]) -> GeminiResponse:
    return GeminiResponse(
        text=json.dumps({"invoices": invoices}),
        metrics=ExtractionMetrics(
            api_requests=1, successful_requests=1,
            input_tokens=100, output_tokens=30, total_tokens=130,
        ),
    )


def _extract(processed, responses: list[GeminiResponse]):
    client = Mock()
    client.models.count_tokens.return_value.total_tokens = 100
    request = Mock(side_effect=responses)
    headers = {
        doc.document_id: set(doc.dataframes)
        for doc in processed.documents
        if hasattr(doc, "dataframes")
    }
    extracted = extract_documents(
        processed.documents, client,
        header_sheets_by_document=headers, request_fn=request,
    )
    return extracted, request, client


def test_full_workflow_pdf_csv_xls_xlsx_and_final_json() -> None:
    csv_content, xls_content, xlsx_content = _tabular_bytes()
    processed = process_batch({
        "invoice.pdf": _pdf_bytes(),
        "records.csv": csv_content,
        "legacy.xls": xls_content,
        "modern.xlsx": xlsx_content,
    })
    assert all(doc.status == ProcessingStatus.SUCCESS for doc in processed.documents)
    originals = {
        doc.document_id: doc.metadata.file_size_bytes for doc in processed.documents
    }
    extracted, request, client = _extract(processed, [
        _response([_invoice_payload(number=f"INV-{index:03d}")])
        for index in range(1, 5)
    ])
    before = [result.model_dump() for result in extracted]
    validated = validate_documents(extracted)
    payload = serialize_validation_results(validated)
    assert [doc["document_id"] for doc in payload["documents"]] == [
        doc.document_id for doc in processed.documents
    ]
    assert [doc["file_type"] for doc in payload["documents"]] == [
        "pdf", "csv", "xls", "xlsx"
    ]
    assert payload["total_documents"] == payload["total_invoices"] == 4
    assert payload["valid_invoices"] == 4
    assert payload["documents_requiring_review"] == 0
    assert payload["total_issues"] == 0
    assert all(doc["status"] == "valid" for doc in payload["documents"])
    assert payload["documents"][0]["invoices"][0]["invoice"]["sources"][0][
        "page_numbers"
    ] == [1]
    for document in payload["documents"][1:]:
        assert document["invoices"][0]["invoice"]["sources"][0]["sheet_name"]
    assert all(doc["metrics"]["total_tokens"] == 130 for doc in payload["documents"])
    assert [result.model_dump() for result in extracted] == before
    assert all(doc.metadata.file_size_bytes == originals[doc.document_id]
               for doc in processed.documents)
    assert request.call_count == client.models.count_tokens.call_count == 4
    assert json.loads(json.dumps(payload)) == payload
    assert serialize_validation_results(
        validate_documents(serialize_extraction_results(extracted))
    ) == payload


@pytest.mark.parametrize("conflict", [False, True])
def test_full_workflow_matching_and_conflicting_pdf_excel(conflict: bool) -> None:
    _csv, _xls, xlsx_content = _tabular_bytes()
    processed = process_batch({"invoice.pdf": _pdf_bytes(), "copy.xlsx": xlsx_content})
    second = _invoice_payload(total="130.00" if conflict else "125.00")
    extracted, request, _client = _extract(
        processed, [_response([_invoice_payload()]), _response([second])]
    )
    batch = validate_documents(extracted)
    assert request.call_count == 2
    assert batch.total_documents == batch.total_invoices == 2
    assert batch.documents_requiring_review == 2
    for document in batch.documents:
        codes = {issue.code for issue in document.invoices[0].issues}
        assert ValidationIssueCode.DUPLICATE_INVOICE in codes
        assert (ValidationIssueCode.CROSS_DOCUMENT_MISMATCH in codes) is conflict
        assert document.invoices[0].requires_manual_review


def test_full_workflow_duplicates_and_currency_mismatch() -> None:
    csv_content, _xls, _xlsx = _tabular_bytes()
    processed = process_batch({"invoice.pdf": _pdf_bytes(), "copy.csv": csv_content})
    other_currency = _invoice_payload(currency="EUR", total="999.00")
    extracted, request, _client = _extract(processed, [
        _response([_invoice_payload(), _invoice_payload()]),
        _response([other_currency]),
    ])
    batch = validate_documents(extracted)
    assert request.call_count == 2
    assert batch.total_invoices == batch.invoices_requiring_review == 3
    for document in batch.documents:
        for invoice in document.invoices:
            codes = {issue.code for issue in invoice.issues}
            assert ValidationIssueCode.DUPLICATE_INVOICE in codes
            assert {
                issue.field for issue in invoice.issues
                if issue.code == ValidationIssueCode.CROSS_DOCUMENT_MISMATCH
            } == {"currency"}


@pytest.mark.parametrize(
    ("changes", "expected_fields"),
    [
        ({"invoice_number": None}, {"invoice_number"}),
        ({"tax": "0.00", "total": "100.00"}, set()),
        ({"total": "invalid"}, {"total"}),
        ({"tax": "-5.00", "total": "95.00"}, {"tax"}),
        ({"line_items": [{"description": "Widget", "quantity": "2", "unit_price": "50.00", "amount": "90.00"}]}, {"amount", "subtotal"}),
        ({"subtotal": "110.00", "total": "150.00"}, {"subtotal", "total"}),
        ({"total": "125.01"}, set()),
        ({"total": "125.02"}, {"total"}),
    ],
)
def test_full_workflow_field_and_financial_cases(
    changes: dict, expected_fields: set[str]
) -> None:
    processed = process_batch({"invoice.pdf": _pdf_bytes()})
    extracted, request, _client = _extract(
        processed, [_response([_invoice_payload(**changes)])]
    )
    document = validate_documents(extracted).documents[0]
    fields = {issue.field for issue in document.invoices[0].issues}
    assert expected_fields <= fields
    assert document.invoices[0].requires_manual_review is bool(expected_fields)
    if changes.get("total") == "invalid":
        assert document.invoices[0].invoice.total is None
        assert any(issue.code == ValidationIssueCode.UNCERTAIN_FIELD
                   for issue in document.invoices[0].issues)
    assert request.call_count == 1


def test_full_workflow_partial_failed_empty_and_duplicate_ids() -> None:
    processed = process_batch({
        "partial.pdf": _pdf_bytes(page_count=2),
        "failed.pdf": b"broken PDF",
        "empty.pdf": _pdf_bytes(),
    })
    assert processed.documents[1].status == ProcessingStatus.FAILED
    client = Mock()
    client.models.count_tokens.return_value.total_tokens = 100
    request = Mock(side_effect=[
        _response([_invoice_payload()]),
        _response([]),
    ])
    extracted = extract_documents(
        processed.documents, client, max_pages=1, max_chunks=1, request_fn=request,
    )
    assert request.call_count == 2
    assert [item.status for item in extracted] == [
        ProcessingStatus.PARTIAL_SUCCESS,
        ProcessingStatus.FAILED,
        ProcessingStatus.SUCCESS,
    ]
    validated = validate_documents(extracted)
    payload = serialize_validation_results(validated)
    assert payload["total_documents"] == 3
    assert len(payload["documents"]) == 3
    assert payload["documents"][0]["status"] == "requires_review"
    assert payload["documents"][1]["status"] == "not_validated"
    assert payload["documents"][2]["status"] == "not_validated"
    assert all(doc["requires_manual_review"] for doc in payload["documents"])
    assert payload["documents"][1]["errors"]
    assert payload["documents"][0]["metrics"]["api_requests"] == 1
    assert payload["documents"][2]["invoices"] == []

    duplicate = [extracted[0], extracted[0].model_copy(deep=True)]
    with pytest.raises(ValueError, match="Duplicate document IDs"):
        validate_documents(duplicate)
