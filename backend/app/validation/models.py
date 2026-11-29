"""Validation results and configurable rules for extracted invoices."""

from decimal import Decimal
from enum import Enum

from pydantic import Field, computed_field, model_validator

from app.ai_extraction.models import (
    ExtractionMetrics,
    InvoiceData,
    InvoiceLineItem,
    SourceReference,
)
from app.document_processing.models import OutputModel, ProcessingError, ProcessingStatus


class ValidationStatus(str, Enum):
    """Outcome of financial validation."""

    VALID = "valid"
    REQUIRES_REVIEW = "requires_review"
    NOT_VALIDATED = "not_validated"


class ValidationIssueCode(str, Enum):
    """Supported validation issue categories."""

    MISSING_FIELD = "MISSING_FIELD"
    UNCERTAIN_FIELD = "UNCERTAIN_FIELD"
    INVALID_NUMERIC_VALUE = "INVALID_NUMERIC_VALUE"
    NEGATIVE_VALUE = "NEGATIVE_VALUE"
    LINE_ITEM_MISMATCH = "LINE_ITEM_MISMATCH"
    SUBTOTAL_MISMATCH = "SUBTOTAL_MISMATCH"
    TOTAL_MISMATCH = "TOTAL_MISMATCH"
    CALCULATION_UNVERIFIABLE = "CALCULATION_UNVERIFIABLE"
    DUPLICATE_INVOICE = "DUPLICATE_INVOICE"
    CROSS_DOCUMENT_MISMATCH = "CROSS_DOCUMENT_MISMATCH"
    EXTRACTION_INCOMPLETE = "EXTRACTION_INCOMPLETE"


class ValidationIssue(OutputModel):
    """An individual validation issue."""

    code: ValidationIssueCode
    field: str = Field(min_length=1)
    message: str = Field(min_length=1)
    expected_value: str | None = None
    actual_value: str | None = None
    difference: Decimal | None = None
    line_item_index: int | None = Field(default=None, ge=0)
    sources: list[SourceReference] = Field(default_factory=list)


class InvoiceValidationResult(OutputModel):
    """Validation result for an individual invoice."""

    invoice_index: int = Field(ge=0)
    invoice: InvoiceData
    issues: list[ValidationIssue] = Field(default_factory=list)

    @computed_field
    @property
    def status(self) -> ValidationStatus:
        if self.issues:
            return ValidationStatus.REQUIRES_REVIEW
        return ValidationStatus.VALID

    @computed_field
    @property
    def requires_manual_review(self) -> bool:
        return bool(self.issues)

    @computed_field
    @property
    def issue_count(self) -> int:
        return len(self.issues)


class DocumentValidationResult(OutputModel):
    """Validation results for a single document."""

    document_id: str = Field(min_length=1)
    filename: str = Field(min_length=1)
    file_type: str | None = None
    extraction_status: ProcessingStatus
    invoices: list[InvoiceValidationResult] = Field(default_factory=list)
    issues: list[ValidationIssue] = Field(default_factory=list)
    metrics: ExtractionMetrics = Field(default_factory=ExtractionMetrics)
    warnings: list[str] = Field(default_factory=list)
    errors: list[ProcessingError] = Field(default_factory=list)

    @computed_field
    @property
    def invoice_count(self) -> int:
        return len(self.invoices)

    @computed_field
    @property
    def status(self) -> ValidationStatus:
        if self.extraction_status == ProcessingStatus.FAILED or not self.invoices:
            return ValidationStatus.NOT_VALIDATED
        if (
            self.extraction_status == ProcessingStatus.PARTIAL_SUCCESS
            or self.issues
            or any(invoice.requires_manual_review for invoice in self.invoices)
        ):
            return ValidationStatus.REQUIRES_REVIEW
        return ValidationStatus.VALID

    @computed_field
    @property
    def requires_manual_review(self) -> bool:
        return self.status != ValidationStatus.VALID

    @computed_field
    @property
    def issue_count(self) -> int:
        return len(self.issues) + sum(invoice.issue_count for invoice in self.invoices)


class BatchValidationResult(OutputModel):
    """Combined validation results for all documents."""

    documents: list[DocumentValidationResult] = Field(default_factory=list)

    @computed_field
    @property
    def total_documents(self) -> int:
        return len(self.documents)

    @computed_field
    @property
    def total_invoices(self) -> int:
        return sum(document.invoice_count for document in self.documents)

    @computed_field
    @property
    def valid_invoices(self) -> int:
        return sum(
            invoice.status == ValidationStatus.VALID
            for document in self.documents
            for invoice in document.invoices
        )

    @computed_field
    @property
    def invoices_requiring_review(self) -> int:
        return sum(
            invoice.requires_manual_review
            for document in self.documents
            for invoice in document.invoices
        )

    @computed_field
    @property
    def documents_requiring_review(self) -> int:
        return sum(document.requires_manual_review for document in self.documents)

    @computed_field
    @property
    def total_issues(self) -> int:
        return sum(document.issue_count for document in self.documents)


class ValidationConfig(OutputModel):
    """Configuration for financial validation rules."""

    monetary_tolerance: Decimal = Field(
        default=Decimal("0.01"), ge=0, allow_inf_nan=False
    )
    required_invoice_fields: tuple[str, ...] = (
        "invoice_number",
        "invoice_date",
        "supplier_name",
        "customer_name",
        "subtotal",
        "tax",
        "total",
        "currency",
        "line_items",
    )
    required_line_item_fields: tuple[str, ...] = (
        "description",
        "quantity",
        "unit_price",
        "amount",
    )

    @model_validator(mode="after")
    def validate_required_field_names(self) -> "ValidationConfig":
        """Reject required-field names absent from the extraction models."""
        unknown_invoice = set(self.required_invoice_fields) - set(InvoiceData.model_fields)
        unknown_item = set(self.required_line_item_fields) - set(
            InvoiceLineItem.model_fields
        )
        if unknown_invoice or unknown_item:
            raise ValueError("Configured required fields must exist on invoice models.")
        return self
