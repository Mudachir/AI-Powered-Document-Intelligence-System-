"""Standardized invoice extraction output models."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import BeforeValidator, Field, StrictStr, model_validator

from app.document_processing.models import (
    OutputModel,
    ProcessingError,
    ProcessingStatus,
)


def validate_decimal_input(value: object) -> object:
    """Reject boolean values as financial numbers."""
    if isinstance(value, bool):
        raise ValueError("Boolean values cannot represent numeric amounts.")
    return value


def validate_date_input(value: object) -> date:
    """Accept date objects or canonical ISO date strings."""
    if type(value) is date:
        return value

    if isinstance(value, str):
        try:
            parsed_date = date.fromisoformat(value)
        except ValueError:
            raise ValueError("Date must use YYYY-MM-DD format.") from None

        if parsed_date.isoformat() == value:
            return parsed_date

    raise ValueError("Date must use YYYY-MM-DD format.")


InvoiceDecimal = Annotated[
    Decimal,
    BeforeValidator(validate_decimal_input),
    Field(allow_inf_nan=False),
]

InvoiceDate = Annotated[
    date,
    BeforeValidator(validate_date_input),
]


class SourceReference(OutputModel):
    """Location of extracted information in a document."""

    page_numbers: list[Annotated[int, Field(strict=True, ge=1)]] = Field(
        default_factory=list
    )
    sheet_name: StrictStr | None = None
    row_start: int | None = Field(default=None, strict=True, ge=1)
    row_end: int | None = Field(default=None, strict=True, ge=1)

    @model_validator(mode="after")
    def validate_source(self) -> Self:
        """Keep page and tabular locations separate and complete."""
        has_pages = bool(self.page_numbers)
        has_rows = self.row_start is not None or self.row_end is not None

        if has_pages and (self.sheet_name is not None or has_rows):
            raise ValueError("Page and tabular references must be separate.")

        if has_rows:
            if self.row_start is None or self.row_end is None:
                raise ValueError("Both row boundaries are required.")
            if not self.sheet_name:
                raise ValueError("Row references require a sheet name.")
            if self.row_start > self.row_end:
                raise ValueError("Row start cannot exceed row end.")

        if not has_pages and not self.sheet_name:
            raise ValueError("A source reference must identify a page or sheet.")

        return self


class ExtractionIssue(OutputModel):
    """Missing, uncertain or conflicting extracted information."""

    field_name: StrictStr = Field(min_length=1)
    issue_type: Literal["missing", "ambiguous", "unreadable", "conflicting"]
    message: StrictStr = Field(min_length=1)
    raw_value: StrictStr | None = None
    sources: list[SourceReference] = Field(default_factory=list)


class InvoiceLineItem(OutputModel):
    """One product or service extracted from an invoice."""

    description: StrictStr | None = None
    quantity: InvoiceDecimal | None = None
    unit_price: InvoiceDecimal | None = None
    amount: InvoiceDecimal | None = None
    sources: list[SourceReference] = Field(default_factory=list)
    issues: list[ExtractionIssue] = Field(default_factory=list)


class InvoiceData(OutputModel):
    """Standardized information extracted from one invoice."""

    invoice_number: StrictStr | None = None
    invoice_date: InvoiceDate | None = None
    supplier_name: StrictStr | None = None
    customer_name: StrictStr | None = None
    subtotal: InvoiceDecimal | None = None
    tax: InvoiceDecimal | None = None
    total: InvoiceDecimal | None = None
    currency: StrictStr | None = None
    line_items: list[InvoiceLineItem] = Field(default_factory=list)
    sources: list[SourceReference] = Field(default_factory=list)
    issues: list[ExtractionIssue] = Field(default_factory=list)


class ExtractionMetrics(OutputModel):
    """Operational measurements from AI extraction."""

    processing_time_seconds: float | None = Field(default=None, ge=0)
    api_requests: int = Field(default=0, ge=0)
    successful_requests: int = Field(default=0, ge=0)
    failed_requests: int = Field(default=0, ge=0)
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    total_tokens: int | None = Field(default=None, ge=0)


class InvoiceExtractionResult(OutputModel):
    """Complete AI extraction result for one document."""

    schema_version: Literal["1.0"] = "1.0"
    document_id: StrictStr = Field(min_length=1)
    filename: StrictStr = Field(min_length=1)
    file_type: StrictStr | None = None
    status: ProcessingStatus
    invoices: list[InvoiceData] = Field(default_factory=list)
    metrics: ExtractionMetrics = Field(default_factory=ExtractionMetrics)
    warnings: list[StrictStr] = Field(default_factory=list)
    errors: list[ProcessingError] = Field(default_factory=list)

    @property
    def invoice_count(self) -> int:
        """Return the number of extracted invoice records."""
        return len(self.invoices)
