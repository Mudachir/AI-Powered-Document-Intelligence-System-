"""Decimal-based invoice calculation checks."""

from decimal import Decimal, InvalidOperation

from app.ai_extraction.models import InvoiceData, SourceReference
from app.validation.models import ValidationConfig, ValidationIssue, ValidationIssueCode


def to_valid_decimal(value: object) -> Decimal | None:
    """Convert a value into a finite decimal number."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
        return number if number.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def validate_numeric_values(invoice: InvoiceData) -> list[ValidationIssue]:
    """Identify invalid and negative financial values."""
    issues = []

    def check_value(field, value, sources, index=None):
        if value is None:
            return
        number = to_valid_decimal(value)
        if number is None:
            issues.append(
                ValidationIssue(
                    code=ValidationIssueCode.INVALID_NUMERIC_VALUE,
                    field=field,
                    message=f"Invalid numeric value in '{field}'.",
                    actual_value=str(value),
                    line_item_index=index,
                    sources=sources,
                )
            )
        elif number < 0:
            issues.append(
                ValidationIssue(
                    code=ValidationIssueCode.NEGATIVE_VALUE,
                    field=field,
                    message=f"Negative value in '{field}' requires review.",
                    actual_value=str(value),
                    line_item_index=index,
                    sources=sources,
                )
            )

    for field in ("subtotal", "tax", "total"):
        check_value(field, getattr(invoice, field), invoice.sources)
    for index, item in enumerate(invoice.line_items):
        for field in ("quantity", "unit_price", "amount"):
            check_value(
                field, getattr(item, field), item.sources or invoice.sources, index
            )
    return issues


def compare_financial_values(
    expected: Decimal,
    actual: Decimal,
    field: str,
    code: ValidationIssueCode,
    message: str,
    config: ValidationConfig,
    sources: list[SourceReference],
    line_item_index: int | None = None,
) -> ValidationIssue | None:
    """Compare financial values using monetary tolerance."""
    difference = abs(actual - expected)
    if difference <= config.monetary_tolerance:
        return None
    return ValidationIssue(
        code=code,
        field=field,
        message=message,
        expected_value=str(expected),
        actual_value=str(actual),
        difference=difference,
        line_item_index=line_item_index,
        sources=sources,
    )


def validate_line_item_calculations(
    invoice: InvoiceData, config: ValidationConfig
) -> list[ValidationIssue]:
    """Validate individual line-item calculations."""
    issues = []
    for index, item in enumerate(invoice.line_items):
        quantity = to_valid_decimal(item.quantity)
        unit_price = to_valid_decimal(item.unit_price)
        amount = to_valid_decimal(item.amount)
        sources = item.sources or invoice.sources
        if any(value is None for value in (quantity, unit_price, amount)):
            issues.append(
                ValidationIssue(
                    code=ValidationIssueCode.CALCULATION_UNVERIFIABLE,
                    field="amount",
                    message=(
                        "Line-item calculation cannot be verified "
                        "because required numeric values are unavailable."
                    ),
                    line_item_index=index,
                    sources=sources,
                )
            )
            continue
        expected_amount = quantity * unit_price
        issue = compare_financial_values(
            expected=expected_amount,
            actual=amount,
            field="amount",
            code=ValidationIssueCode.LINE_ITEM_MISMATCH,
            message="Line-item amount does not match quantity multiplied by unit price.",
            config=config,
            sources=sources,
            line_item_index=index,
        )
        if issue is not None:
            issues.append(issue)
    return issues


def validate_invoice_calculations(
    invoice: InvoiceData, config: ValidationConfig
) -> list[ValidationIssue]:
    """Validate invoice subtotal and total calculations."""
    issues = []
    subtotal = to_valid_decimal(invoice.subtotal)
    tax = to_valid_decimal(invoice.tax)
    total = to_valid_decimal(invoice.total)
    line_amounts = [to_valid_decimal(item.amount) for item in invoice.line_items]

    if (
        subtotal is not None
        and line_amounts
        and all(amount is not None for amount in line_amounts)
    ):
        expected_subtotal = sum(line_amounts, Decimal("0"))
        issue = compare_financial_values(
            expected=expected_subtotal,
            actual=subtotal,
            field="subtotal",
            code=ValidationIssueCode.SUBTOTAL_MISMATCH,
            message="Subtotal does not match the sum of line-item amounts.",
            config=config,
            sources=invoice.sources,
        )
        if issue is not None:
            issues.append(issue)
    else:
        issues.append(
            ValidationIssue(
                code=ValidationIssueCode.CALCULATION_UNVERIFIABLE,
                field="subtotal",
                message=(
                    "Subtotal calculation cannot be verified "
                    "because required values are unavailable."
                ),
                sources=invoice.sources,
            )
        )

    if all(value is not None for value in (subtotal, tax, total)):
        expected_total = subtotal + tax
        issue = compare_financial_values(
            expected=expected_total,
            actual=total,
            field="total",
            code=ValidationIssueCode.TOTAL_MISMATCH,
            message="Total does not match subtotal plus tax.",
            config=config,
            sources=invoice.sources,
        )
        if issue is not None:
            issues.append(issue)
    else:
        issues.append(
            ValidationIssue(
                code=ValidationIssueCode.CALCULATION_UNVERIFIABLE,
                field="total",
                message=(
                    "Total calculation cannot be verified "
                    "because required values are unavailable."
                ),
                sources=invoice.sources,
            )
        )
    return issues


def validate_invoice_financials(
    invoice: InvoiceData, config: ValidationConfig | None = None
) -> list[ValidationIssue]:
    """Execute all financial validation rules."""
    if config is None:
        config = ValidationConfig()
    return (
        validate_numeric_values(invoice)
        + validate_line_item_calculations(invoice, config)
        + validate_invoice_calculations(invoice, config)
    )
