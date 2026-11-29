"""Identify potential duplicate invoices without changing extracted records."""

from collections import defaultdict

from app.ai_extraction.models import InvoiceData, InvoiceExtractionResult
from app.document_processing.models import ProcessingStatus
from app.validation.models import ValidationIssue, ValidationIssueCode


def normalize_invoice_identity(value: str | None) -> str | None:
    """Normalize text for invoice identity comparison."""
    if value is None:
        return None
    normalized = " ".join(value.split()).casefold()
    return normalized or None


def get_invoice_identity(invoice: InvoiceData) -> tuple[str, str] | None:
    """Identify an invoice using supplier and invoice number."""
    supplier = normalize_invoice_identity(invoice.supplier_name)
    invoice_number = normalize_invoice_identity(invoice.invoice_number)
    if supplier is None or invoice_number is None:
        return None
    return supplier, invoice_number


def group_invoices_by_identity(
    documents: list[InvoiceExtractionResult],
) -> dict:
    """Group extracted invoices by normalized identity."""
    groups = defaultdict(list)
    for document in documents:
        if document.status == ProcessingStatus.FAILED:
            continue
        for index, invoice in enumerate(document.invoices):
            identity = get_invoice_identity(invoice)
            if identity is None:
                continue
            groups[identity].append(
                {
                    "document_id": document.document_id,
                    "filename": document.filename,
                    "invoice_index": index,
                    "invoice": invoice,
                }
            )
    return dict(groups)


def create_duplicate_issue(current: dict, related: list[dict]) -> ValidationIssue:
    """Create a validation issue for a potential duplicate."""
    related_references = [
        (
            f"{entry['filename']} "
            f"(document ID: {entry['document_id']}, "
            f"invoice index: {entry['invoice_index']})"
        )
        for entry in related
    ]
    invoice = current["invoice"]
    return ValidationIssue(
        code=ValidationIssueCode.DUPLICATE_INVOICE,
        field="invoice_number",
        message=(
            "Potential duplicate invoice detected. "
            "Matching records: " + "; ".join(related_references)
        ),
        actual_value=invoice.invoice_number,
        sources=invoice.sources,
    )


def detect_duplicate_invoices(
    documents: list[InvoiceExtractionResult],
) -> dict[tuple[str, int], list[ValidationIssue]]:
    """Detect potential duplicate invoices in a document batch."""
    groups = group_invoices_by_identity(documents)
    duplicate_issues = {}
    for entries in groups.values():
        if len(entries) < 2:
            continue
        for current in entries:
            current_key = (current["document_id"], current["invoice_index"])
            related = [
                entry
                for entry in entries
                if (entry["document_id"], entry["invoice_index"]) != current_key
            ]
            if related:
                duplicate_issues[current_key] = [
                    create_duplicate_issue(current, related)
                ]
    return duplicate_issues
