"""Normalized output contracts for future document processors.

Public JSON includes computed fields. Exclude computed fields when exporting
JSON for revalidation with the models' extra-field rejection policy.
"""

from enum import Enum
from typing import Literal, Self
from uuid import uuid4

from pydantic import (
    BaseModel,
    computed_field,
    ConfigDict,
    Field,
    model_validator,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
)


class ProcessingStatus(str, Enum):
    """Final outcome of document processing."""

    SUCCESS = "success"
    PARTIAL_SUCCESS = "partial_success"
    FAILED = "failed"


class ExtractionMethod(str, Enum):
    """Method used to extract document content."""

    NATIVE = "native"
    OCR = "ocr"
    MIXED = "mixed"
    NONE = "none"


CellValue = StrictStr | StrictInt | StrictFloat | StrictBool | None


class OutputModel(BaseModel):
    """Shared validation behavior for normalized outputs."""

    model_config = ConfigDict(
        extra="forbid",
        allow_inf_nan=False,
        validate_assignment=True,
    )


class DocumentMetadata(OutputModel):
    """Metadata about the original document."""

    file_size_bytes: int = Field(ge=0)
    page_count: int | None = Field(default=None, ge=0)
    sheet_count: int | None = Field(default=None, ge=0)


class ProcessingError(OutputModel):
    """Standardized document-processing error."""

    error_code: str = Field(min_length=1)
    stage: str = Field(min_length=1)
    message: str = Field(min_length=1)

    page_number: int | None = Field(default=None, ge=1)
    sheet_name: str | None = None
    row_number: int | None = Field(default=None, ge=1)
    column_name: str | None = None

    recoverable: bool = False


class ProcessingMetrics(OutputModel):
    """Processing duration and unit-level statistics."""

    processing_time_seconds: float = Field(default=0.0, ge=0)
    successful_units: int = Field(default=0, ge=0)
    partial_units: int = Field(default=0, ge=0)
    failed_units: int = Field(default=0, ge=0)

    @computed_field
    @property
    def total_units(self) -> int:
        return self.successful_units + self.partial_units + self.failed_units


class PageResult(OutputModel):
    """Extracted content from a PDF page or image frame."""

    page_number: int = Field(ge=1)
    status: ProcessingStatus
    extraction_method: ExtractionMethod = ExtractionMethod.NONE
    text: str = ""
    ocr_confidence: float | None = Field(default=None, ge=0, le=100)
    processing_time_seconds: float = Field(default=0.0, ge=0)
    warnings: list[str] = Field(default_factory=list)
    errors: list[ProcessingError] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_ocr_confidence(self) -> Self:
        """Require OCR-based extraction when confidence is present."""
        if (
            self.extraction_method
            in (ExtractionMethod.NATIVE, ExtractionMethod.NONE)
            and self.ocr_confidence is not None
        ):
            raise ValueError("OCR confidence requires OCR-based extraction.")
        return self


class RowResult(OutputModel):
    """One structured spreadsheet row."""

    row_number: int = Field(ge=1)
    values: list[CellValue] = Field(default_factory=list)


class SheetResult(OutputModel):
    """Structured data from an Excel sheet or CSV table."""

    sheet_name: str = Field(min_length=1)
    sheet_index: int = Field(ge=1)
    status: ProcessingStatus
    columns: list[str] = Field(default_factory=list)
    rows: list[RowResult] = Field(default_factory=list)
    processing_time_seconds: float = Field(default=0.0, ge=0)
    warnings: list[str] = Field(default_factory=list)
    errors: list[ProcessingError] = Field(default_factory=list)

    @computed_field
    @property
    def row_count(self) -> int:
        return len(self.rows)

    @computed_field
    @property
    def column_count(self) -> int:
        return len(self.columns)

    @model_validator(mode="after")
    def validate_rows(self) -> Self:
        """Check source row numbers, columns, and row dimensions."""
        row_numbers = [row.row_number for row in self.rows]
        if len(row_numbers) != len(set(row_numbers)):
            raise ValueError("Duplicate source row numbers are not allowed.")

        if len(self.columns) != len(set(self.columns)):
            raise ValueError("Duplicate source columns are not allowed.")

        for row in self.rows:
            if len(row.values) != len(self.columns):
                raise ValueError(
                    f"Row {row.row_number} does not match "
                    "the number of columns."
                )
        return self


class DocumentResult(OutputModel):
    """Complete normalized result for one document."""

    schema_version: Literal["1.0"] = "1.0"
    document_id: str = Field(default_factory=lambda: str(uuid4()), min_length=1)
    filename: str = Field(min_length=1)
    file_type: str | None = None
    status: ProcessingStatus
    metadata: DocumentMetadata
    pages: list[PageResult] = Field(default_factory=list)
    sheets: list[SheetResult] = Field(default_factory=list)
    metrics: ProcessingMetrics = Field(default_factory=ProcessingMetrics)
    warnings: list[str] = Field(default_factory=list)
    errors: list[ProcessingError] = Field(default_factory=list)


class BatchResult(OutputModel):
    """Collection of multiple document-processing results."""

    batch_id: str = Field(default_factory=lambda: str(uuid4()), min_length=1)
    documents: list[DocumentResult] = Field(default_factory=list)
    processing_time_seconds: float = Field(default=0.0, ge=0)

    @computed_field
    @property
    def total_documents(self) -> int:
        return len(self.documents)

    @computed_field
    @property
    def successful_documents(self) -> int:
        return sum(
            document.status == ProcessingStatus.SUCCESS
            for document in self.documents
        )

    @computed_field
    @property
    def partially_successful_documents(self) -> int:
        return sum(
            document.status == ProcessingStatus.PARTIAL_SUCCESS
            for document in self.documents
        )

    @computed_field
    @property
    def failed_documents(self) -> int:
        return sum(
            document.status == ProcessingStatus.FAILED
            for document in self.documents
        )

    @computed_field
    @property
    def success_rate(self) -> float:
        if self.total_documents == 0:
            return 0.0
        return round(
            self.successful_documents / self.total_documents * 100,
            2,
        )

    @computed_field
    @property
    def failure_rate(self) -> float:
        if self.total_documents == 0:
            return 0.0
        return round(
            self.failed_documents / self.total_documents * 100,
            2,
        )

    @computed_field
    @property
    def partial_success_rate(self) -> float:
        if self.total_documents == 0:
            return 0.0
        return round(
            self.partially_successful_documents / self.total_documents * 100,
            2,
        )
