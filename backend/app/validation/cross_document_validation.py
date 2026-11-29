"""Compare matching invoices extracted from different documents."""

from collections import defaultdict
from decimal import Decimal
from itertools import combinations

from app.ai_extraction.models import InvoiceData, InvoiceExtractionResult, SourceReference
from app.validation.duplicate_detection import (
    group_invoices_by_identity,
    normalize_invoice_identity,
)
from app.validation.field_validation import is_missing_value
from app.validation.financial_validation import compare_financial_values, to_valid_decimal
from app.validation.models import ValidationConfig, ValidationIssue, ValidationIssueCode


def compare_cross_document_field(
    field: str,
    first_value: object,
    second_value: object,
    first: dict,
    second: dict,
    config: ValidationConfig,
    numeric: bool = False,
    line_item_index: int | None = None,
    sources: list[SourceReference] | None = None,
) -> ValidationIssue | None:
    """Compare a field between two matching invoices."""
    if is_missing_value(first_value) or is_missing_value(second_value):
        return None
    message = (
        f"'{field}' differs from the matching invoice in "
        f"{second['filename']} "
        f"(document ID: {second['document_id']}, "
        f"invoice index: {second['invoice_index']})."
    )
    issue_sources = sources if sources is not None else first["invoice"].sources
    if numeric:
        actual = to_valid_decimal(first_value)
        expected = to_valid_decimal(second_value)
        if actual is None or expected is None:
            return None
        return compare_financial_values(
            expected=expected,
            actual=actual,
            field=field,
            code=ValidationIssueCode.CROSS_DOCUMENT_MISMATCH,
            message=message,
            config=config,
            sources=issue_sources,
            line_item_index=line_item_index,
        )

    first_normalized = normalize_invoice_identity(str(first_value))
    second_normalized = normalize_invoice_identity(str(second_value))
    if first_normalized == second_normalized:
        return None
    return ValidationIssue(
        code=ValidationIssueCode.CROSS_DOCUMENT_MISMATCH,
        field=field,
        message=message,
        expected_value=str(second_value),
        actual_value=str(first_value),
        line_item_index=line_item_index,
        sources=issue_sources,
    )


def have_matching_currencies(first: InvoiceData, second: InvoiceData) -> bool:
    """Check whether monetary values are comparable."""
    first_currency = normalize_invoice_identity(first.currency)
    second_currency = normalize_invoice_identity(second.currency)
    return first_currency is not None and first_currency == second_currency


def compare_invoice_fields(
    first: dict, second: dict, config: ValidationConfig
) -> list[ValidationIssue]:
    """Compare invoice-level fields across documents."""
    issues = []
    first_invoice = first["invoice"]
    second_invoice = second["invoice"]
    for field in ("invoice_date", "customer_name", "currency"):
        issue = compare_cross_document_field(
            field=field,
            first_value=getattr(first_invoice, field),
            second_value=getattr(second_invoice, field),
            first=first,
            second=second,
            config=config,
        )
        if issue is not None:
            issues.append(issue)

    if have_matching_currencies(first_invoice, second_invoice):
        for field in ("subtotal", "tax", "total"):
            issue = compare_cross_document_field(
                field=field,
                first_value=getattr(first_invoice, field),
                second_value=getattr(second_invoice, field),
                first=first,
                second=second,
                config=config,
                numeric=True,
            )
            if issue is not None:
                issues.append(issue)
    return issues


def group_line_items_by_description(invoice: InvoiceData) -> dict[str, list[int]]:
    """Group line items using normalized descriptions."""
    groups = defaultdict(list)
    for index, item in enumerate(invoice.line_items):
        description = normalize_invoice_identity(item.description)
        if description is not None:
            groups[description].append(index)
    return dict(groups)


def compare_invoice_line_items(
    first: dict, second: dict, config: ValidationConfig
) -> list[ValidationIssue]:
    """Compare reliably matching line items."""
    issues = []
    first_invoice = first["invoice"]
    second_invoice = second["invoice"]
    first_groups = group_line_items_by_description(first_invoice)
    second_groups = group_line_items_by_description(second_invoice)

    if first_invoice.line_items and second_invoice.line_items:
        issue = compare_cross_document_field(
            field="line_item_count",
            first_value=len(first_invoice.line_items),
            second_value=len(second_invoice.line_items),
            first=first,
            second=second,
            config=config,
        )
        if issue is not None:
            issues.append(issue)

    matching_currency = have_matching_currencies(first_invoice, second_invoice)
    exact_config = config.model_copy(update={"monetary_tolerance": Decimal("0")})
    for description, first_indices in first_groups.items():
        if len(first_indices) == 1 and description not in second_groups:
            first_index = first_indices[0]
            first_item = first_invoice.line_items[first_index]
            issues.append(
                ValidationIssue(
                    code=ValidationIssueCode.CROSS_DOCUMENT_MISMATCH,
                    field="description",
                    message=(
                        "Line-item description is absent from the matching invoice in "
                        f"{second['filename']} (document ID: {second['document_id']}, "
                        f"invoice index: {second['invoice_index']})."
                    ),
                    actual_value=first_item.description,
                    line_item_index=first_index,
                    sources=first_item.sources or first_invoice.sources,
                )
            )
    for description, second_indices in second_groups.items():
        if len(second_indices) == 1 and description not in first_groups:
            second_item = second_invoice.line_items[second_indices[0]]
            issues.append(
                ValidationIssue(
                    code=ValidationIssueCode.CROSS_DOCUMENT_MISMATCH,
                    field="description",
                    message=(
                        "Matching invoice contains a line-item description absent "
                        f"from this invoice: {second['filename']} "
                        f"(document ID: {second['document_id']}, "
                        f"invoice index: {second['invoice_index']})."
                    ),
                    expected_value=second_item.description,
                    sources=first_invoice.sources,
                )
            )
    for description, first_indices in first_groups.items():
        second_indices = second_groups.get(description, [])
        if len(first_indices) != 1 or len(second_indices) != 1:
            continue
        first_index = first_indices[0]
        second_index = second_indices[0]
        first_item = first_invoice.line_items[first_index]
        second_item = second_invoice.line_items[second_index]
        fields = ["quantity"]
        if matching_currency:
            fields.extend(["unit_price", "amount"])
        for field in fields:
            issue = compare_cross_document_field(
                field=field,
                first_value=getattr(first_item, field),
                second_value=getattr(second_item, field),
                first=first,
                second=second,
                config=exact_config if field == "quantity" else config,
                numeric=True,
                line_item_index=first_index,
                sources=first_item.sources or first_invoice.sources,
            )
            if issue is not None:
                issues.append(issue)
    return issues


def validate_cross_documents(
    documents: list[InvoiceExtractionResult],
    config: ValidationConfig | None = None,
) -> dict[tuple[str, int], list[ValidationIssue]]:
    """Validate matching invoices across different documents."""
    if config is None:
        config = ValidationConfig()
    groups = group_invoices_by_identity(documents)
    cross_document_issues = defaultdict(list)
    for entries in groups.values():
        for first, second in combinations(entries, 2):
            if first["document_id"] == second["document_id"]:
                continue
            for current, related in ((first, second), (second, first)):
                issues = compare_invoice_fields(
                    current, related, config
                ) + compare_invoice_line_items(current, related, config)
                if issues:
                    key = (current["document_id"], current["invoice_index"])
                    cross_document_issues[key].extend(issues)
    return dict(cross_document_issues)
