"""Conservatively normalize Gemini invoice JSON into existing models."""

import json
import re
from decimal import Decimal, InvalidOperation
from typing import Any, NoReturn

from pydantic import ValidationError

from app.document_processing.models import (
    DocumentResult,
    ProcessingError,
    ProcessingStatus,
)
from app.document_processing.tabular_models import TabularResult

from .gemini_client import GeminiResponse
from .models import (
    ExtractionIssue,
    InvoiceData,
    InvoiceExtractionResult,
    InvoiceLineItem,
    SourceReference,
    validate_date_input,
)
from .prompts import (
    INVOICE_NUMERIC_FIELDS,
    INVOICE_TEXT_FIELDS,
    LINE_ITEM_NUMERIC_FIELDS,
    LINE_ITEM_TEXT_FIELDS,
)


def normalize_numeric_value(value: Any) -> Decimal | None:
    """Normalize only unambiguous decimal and Western grouped numbers."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("Boolean is not a valid numeric value.")
    if not isinstance(value, (str, int, float, Decimal)):
        raise ValueError("Unsupported numeric type.")

    text = str(value).strip()
    if not text:
        return None

    standard_pattern = r"[+-]?\d+(?:\.\d+)?"
    grouped_pattern = r"[+-]?\d{1,3}(?:,\d{3})+\.\d+"
    if re.fullmatch(standard_pattern, text):
        normalized = text
    elif re.fullmatch(grouped_pattern, text):
        normalized = text.replace(",", "")
    else:
        raise ValueError("Invalid or ambiguous numeric format.")

    try:
        number = Decimal(normalized)
    except InvalidOperation:
        raise ValueError("Invalid decimal value.") from None
    if not number.is_finite():
        raise ValueError("Non-finite numeric value.")
    return number


def normalize_extracted_fields(
    data: dict[str, Any],
    text_fields: tuple[str, ...],
    numeric_fields: tuple[str, ...],
) -> tuple[dict[str, Any], list[ExtractionIssue]]:
    """Keep usable values and record fields that cannot be normalized."""
    normalized: dict[str, Any] = {}
    issues: list[ExtractionIssue] = []

    for field_name in text_fields + numeric_fields:
        value = data.get(field_name)
        if value is None:
            normalized[field_name] = None
            continue

        try:
            if field_name in numeric_fields:
                normalized[field_name] = normalize_numeric_value(value)
            elif field_name == "invoice_date":
                normalized[field_name] = validate_date_input(value)
            else:
                if not isinstance(value, str):
                    raise ValueError("Expected a string value.")
                normalized[field_name] = value.strip() or None
        except ValueError:
            normalized[field_name] = None
            issues.append(
                ExtractionIssue(
                    field_name=field_name,
                    issue_type="ambiguous",
                    message="Extracted value could not be normalized safely.",
                    raw_value=str(value),
                )
            )

    return normalized, issues


def parse_single_invoice(data: dict[str, Any]) -> InvoiceData:
    """Parse one invoice while retaining usable fields and line items."""
    if not isinstance(data, dict):
        raise ValueError("Invoice must be a JSON object.")

    fields, issues = normalize_extracted_fields(
        data, INVOICE_TEXT_FIELDS, INVOICE_NUMERIC_FIELDS
    )
    line_items: list[InvoiceLineItem] = []
    raw_line_items = data.get("line_items", [])
    if not isinstance(raw_line_items, list):
        issues.append(
            ExtractionIssue(
                field_name="line_items",
                issue_type="ambiguous",
                message="Expected an array of line items.",
            )
        )
        raw_line_items = []

    for index, item in enumerate(raw_line_items):
        if not isinstance(item, dict):
            issues.append(
                ExtractionIssue(
                    field_name=f"line_items[{index}]",
                    issue_type="ambiguous",
                    message="Invalid line item structure.",
                )
            )
            continue

        item_fields, item_issues = normalize_extracted_fields(
            item, LINE_ITEM_TEXT_FIELDS, LINE_ITEM_NUMERIC_FIELDS
        )
        known_item_fields = set(LINE_ITEM_TEXT_FIELDS + LINE_ITEM_NUMERIC_FIELDS)
        if set(item) - known_item_fields:
            item_issues.append(
                ExtractionIssue(
                    field_name=f"line_items[{index}]",
                    issue_type="ambiguous",
                    message="Unexpected line item fields ignored.",
                )
            )
        line_items.append(InvoiceLineItem(**item_fields, issues=item_issues))

    known_invoice_fields = set(
        INVOICE_TEXT_FIELDS + INVOICE_NUMERIC_FIELDS + ("line_items",)
    )
    if set(data) - known_invoice_fields:
        issues.append(
            ExtractionIssue(
                field_name="invoice",
                issue_type="ambiguous",
                message="Unexpected invoice fields ignored.",
            )
        )

    has_scalar_content = any(value is not None for value in fields.values())
    has_line_content = any(
        getattr(item, field_name) is not None
        for item in line_items
        for field_name in LINE_ITEM_TEXT_FIELDS + LINE_ITEM_NUMERIC_FIELDS
    )
    if not has_scalar_content and not has_line_content:
        raise ValueError("Invoice contains no usable information.")

    return InvoiceData(**fields, line_items=line_items, issues=issues)


def reject_duplicate_json_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Reject repeated keys instead of silently overwriting values."""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key detected.")
        result[key] = value
    return result


def reject_json_constant(value: str) -> NoReturn:
    """Reject non-standard NaN and Infinity JSON constants."""
    raise ValueError("Non-standard JSON numeric constant.")


def parse_invoice_response(
    response_text: str,
) -> tuple[list[InvoiceData], list[ProcessingError]]:
    """Parse independent invoices from a Gemini JSON response."""
    invoices: list[InvoiceData] = []
    parsing_errors: list[ProcessingError] = []
    try:
        payload = json.loads(
            response_text,
            parse_float=Decimal,
            object_pairs_hook=reject_duplicate_json_keys,
            parse_constant=reject_json_constant,
        )
    except (ValueError, TypeError):
        parsing_errors.append(
            ProcessingError(
                error_code="INVALID_GEMINI_JSON",
                stage="response_parsing",
                message="Gemini returned invalid JSON.",
                recoverable=True,
            )
        )
        return invoices, parsing_errors

    if not isinstance(payload, dict) or not isinstance(
        payload.get("invoices"), list
    ):
        parsing_errors.append(
            ProcessingError(
                error_code="INVALID_RESPONSE_STRUCTURE",
                stage="response_parsing",
                message="Response must contain an invoices array.",
                recoverable=True,
            )
        )
        return invoices, parsing_errors

    if set(payload) - {"invoices"}:
        parsing_errors.append(
            ProcessingError(
                error_code="UNEXPECTED_RESPONSE_FIELDS",
                stage="response_parsing",
                message="Unexpected response fields ignored.",
                recoverable=True,
            )
        )

    for index, invoice_data in enumerate(payload["invoices"]):
        try:
            invoices.append(parse_single_invoice(invoice_data))
        except (ValueError, ValidationError):
            parsing_errors.append(
                ProcessingError(
                    error_code="INVALID_INVOICE_STRUCTURE",
                    stage="response_parsing",
                    message=f"Invoice at index {index} could not be parsed.",
                    recoverable=True,
                )
            )

    return invoices, parsing_errors


def build_invoice_extraction_result(
    document: DocumentResult | TabularResult,
    response: GeminiResponse,
) -> InvoiceExtractionResult:
    """Combine one Task 1 result with a parsed Gemini response."""
    warnings = list(document.warnings)
    errors_list = list(document.errors)

    if document.status == ProcessingStatus.FAILED or not response.success:
        if response.error is not None:
            errors_list.append(response.error)
        return InvoiceExtractionResult(
            document_id=document.document_id,
            filename=document.filename,
            file_type=document.file_type,
            status=ProcessingStatus.FAILED,
            metrics=response.metrics,
            warnings=warnings,
            errors=errors_list,
        )

    assert response.text is not None
    invoices, parsing_errors = parse_invoice_response(response.text)
    errors_list.extend(parsing_errors)

    source = None
    if isinstance(document, DocumentResult):
        usable_pages = [
            page.page_number
            for page in document.pages
            if page.status != ProcessingStatus.FAILED and page.text.strip()
        ]
        if len(usable_pages) == 1:
            source = SourceReference(page_numbers=usable_pages)
    elif isinstance(document, TabularResult):
        usable_sheets = [
            sheet_name
            for sheet_name, dataframe in document.dataframes.items()
            if not dataframe.empty
        ]
        if len(usable_sheets) == 1:
            source = SourceReference(sheet_name=usable_sheets[0])

    if source is not None:
        for invoice in invoices:
            invoice.sources = [source.model_copy(deep=True)]
    elif invoices:
        warnings.append("Precise invoice source locations have not been established.")

    has_extraction_issues = any(
        invoice.issues or any(item.issues for item in invoice.line_items)
        for invoice in invoices
    )
    if parsing_errors and not invoices:
        status = ProcessingStatus.FAILED
    elif (
        parsing_errors
        or has_extraction_issues
        or document.status == ProcessingStatus.PARTIAL_SUCCESS
    ):
        status = ProcessingStatus.PARTIAL_SUCCESS
    else:
        status = ProcessingStatus.SUCCESS

    return InvoiceExtractionResult(
        document_id=document.document_id,
        filename=document.filename,
        file_type=document.file_type,
        status=status,
        invoices=invoices,
        metrics=response.metrics,
        warnings=warnings,
        errors=errors_list,
    )
