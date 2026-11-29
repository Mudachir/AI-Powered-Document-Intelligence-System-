"""Required field and extraction uncertainty checks for invoices."""

from app.ai_extraction.models import InvoiceData
from app.validation.models import ValidationConfig, ValidationIssue, ValidationIssueCode


def is_missing_value(value: object) -> bool:
    """Check whether a required field is missing."""
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, tuple, dict)):
        return len(value) == 0
    return False


def validate_required_fields(
    invoice: InvoiceData, config: ValidationConfig
) -> list[ValidationIssue]:
    """Identify missing invoice and line-item fields."""
    issues = []
    for field in config.required_invoice_fields:
        value = getattr(invoice, field)
        if is_missing_value(value):
            issues.append(
                ValidationIssue(
                    code=ValidationIssueCode.MISSING_FIELD,
                    field=field,
                    message=f"Required field '{field}' is missing.",
                    sources=invoice.sources,
                )
            )

    for index, item in enumerate(invoice.line_items):
        for field in config.required_line_item_fields:
            value = getattr(item, field)
            if is_missing_value(value):
                issues.append(
                    ValidationIssue(
                        code=ValidationIssueCode.MISSING_FIELD,
                        field=field,
                        message=f"Line-item field '{field}' is missing.",
                        line_item_index=index,
                        sources=item.sources or invoice.sources,
                    )
                )
    return issues


def validate_extraction_issues(invoice: InvoiceData) -> list[ValidationIssue]:
    """Convert Task 2 extraction issues into validation issues."""
    issues = []
    issue_mapping = {
        "missing": ValidationIssueCode.MISSING_FIELD,
        "ambiguous": ValidationIssueCode.UNCERTAIN_FIELD,
        "unreadable": ValidationIssueCode.UNCERTAIN_FIELD,
        "conflicting": ValidationIssueCode.UNCERTAIN_FIELD,
    }

    def convert_issue(issue, sources, index=None):
        return ValidationIssue(
            code=issue_mapping[issue.issue_type],
            field=issue.field_name,
            message=issue.message,
            actual_value=issue.raw_value,
            line_item_index=index,
            sources=issue.sources or sources,
        )

    for issue in invoice.issues:
        issues.append(convert_issue(issue, invoice.sources))
    for index, item in enumerate(invoice.line_items):
        for issue in item.issues:
            issues.append(
                convert_issue(issue, item.sources or invoice.sources, index)
            )
    return issues


def validate_invoice_fields(
    invoice: InvoiceData, config: ValidationConfig | None = None
) -> list[ValidationIssue]:
    """Run all field-level validation rules."""
    if config is None:
        config = ValidationConfig()
    required_issues = validate_required_fields(invoice, config)
    extraction_issues = validate_extraction_issues(invoice)
    reported_missing = {
        (issue.field, issue.line_item_index)
        for issue in extraction_issues
        if issue.code == ValidationIssueCode.MISSING_FIELD
    }
    unique_issues: list[ValidationIssue] = []
    for issue in required_issues:
        if (issue.field, issue.line_item_index) not in reported_missing:
            unique_issues.append(issue)
    for issue in extraction_issues:
        if issue not in unique_issues:
            unique_issues.append(issue)
    return unique_issues
