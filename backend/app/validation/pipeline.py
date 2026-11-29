"""Unified validation of typed or serialized invoice extraction results."""

import json
from collections.abc import Iterable, Mapping
from typing import Any

from app.ai_extraction.models import InvoiceData, InvoiceExtractionResult
from app.document_processing.models import ProcessingStatus
from app.validation.cross_document_validation import validate_cross_documents
from app.validation.duplicate_detection import detect_duplicate_invoices
from app.validation.field_validation import validate_invoice_fields
from app.validation.financial_validation import validate_invoice_financials
from app.validation.models import (
    BatchValidationResult,
    DocumentValidationResult,
    InvoiceValidationResult,
    ValidationConfig,
    ValidationIssue,
    ValidationIssueCode,
)


def validate_invoice(
    invoice: InvoiceData,
    invoice_index: int = 0,
    config: ValidationConfig | None = None,
    additional_issues: Iterable[ValidationIssue] = (),
) -> InvoiceValidationResult:
    """Apply field, financial and batch-level checks to one invoice."""
    if config is None:
        config = ValidationConfig()
    issues = validate_invoice_fields(invoice, config) + validate_invoice_financials(
        invoice, config
    )
    for issue in additional_issues:
        if issue not in issues:
            issues.append(issue)
    return InvoiceValidationResult(
        invoice_index=invoice_index,
        invoice=invoice.model_copy(deep=True),
        issues=issues,
    )


def validate_document(
    extraction: InvoiceExtractionResult,
    config: ValidationConfig | None = None,
    invoice_issues: Mapping[int, Iterable[ValidationIssue]] | None = None,
) -> DocumentValidationResult:
    """Validate one extraction and retain its metadata and review context."""
    if config is None:
        config = ValidationConfig()
    invoice_issues = invoice_issues or {}
    invoices = [
        validate_invoice(invoice, index, config, invoice_issues.get(index, ()))
        for index, invoice in enumerate(extraction.invoices)
    ]
    issues: list[ValidationIssue] = []
    if extraction.status == ProcessingStatus.FAILED:
        message = "Extraction failed; invoice validation is unavailable."
    elif extraction.status == ProcessingStatus.PARTIAL_SUCCESS:
        message = "Extraction was incomplete; review the available invoice data."
    elif not extraction.invoices:
        message = "No extracted invoices are available for validation."
    elif extraction.errors:
        message = "Extraction reported errors; review the invoice data."
    else:
        message = None
    if message is not None:
        issues.append(
            ValidationIssue(
                code=ValidationIssueCode.EXTRACTION_INCOMPLETE,
                field="extraction",
                message=message,
            )
        )
    return DocumentValidationResult(
        document_id=extraction.document_id,
        filename=extraction.filename,
        file_type=extraction.file_type,
        extraction_status=extraction.status,
        invoices=invoices,
        issues=issues,
        metrics=extraction.metrics.model_copy(deep=True),
        warnings=list(extraction.warnings),
        errors=[error.model_copy(deep=True) for error in extraction.errors],
    )


def _as_extraction_results(
    results: Iterable[InvoiceExtractionResult | Mapping[str, Any]]
    | Mapping[str, Any]
    | str
    | bytes,
) -> list[InvoiceExtractionResult]:
    """Read Task 2's typed list or serialized batch document list."""
    if isinstance(results, (str, bytes)):
        results = json.loads(results)
    if isinstance(results, Mapping):
        results = results["documents"]
    if isinstance(results, (str, bytes)) or not isinstance(results, Iterable):
        raise TypeError("Extraction results must contain an iterable of documents.")
    documents = []
    for result in results:
        if isinstance(result, InvoiceExtractionResult):
            documents.append(result)
        elif isinstance(result, Mapping):
            documents.append(InvoiceExtractionResult.model_validate(result))
        else:
            raise TypeError("Each extraction result must be a model or mapping.")
    return documents


def validate_documents(
    results: Iterable[InvoiceExtractionResult | Mapping[str, Any]]
    | Mapping[str, Any]
    | str
    | bytes,
    config: ValidationConfig | None = None,
) -> BatchValidationResult:
    """Validate an extraction batch in order, including empty and failed results."""
    if config is None:
        config = ValidationConfig()
    documents = _as_extraction_results(results)
    document_ids = [document.document_id for document in documents]
    if len(document_ids) != len(set(document_ids)):
        raise ValueError("Duplicate document IDs are not allowed.")

    duplicate_issues = detect_duplicate_invoices(documents)
    cross_document_issues = validate_cross_documents(documents, config)
    validated = []
    for document in documents:
        invoice_issues = {
            index: [
                *duplicate_issues.get((document.document_id, index), ()),
                *cross_document_issues.get((document.document_id, index), ()),
            ]
            for index in range(len(document.invoices))
        }
        validated.append(validate_document(document, config, invoice_issues))
    return BatchValidationResult(documents=validated)


def serialize_validation_results(batch: BatchValidationResult) -> dict[str, Any]:
    """Export the validated batch with computed summaries as JSON data."""
    return batch.model_dump(mode="json")
