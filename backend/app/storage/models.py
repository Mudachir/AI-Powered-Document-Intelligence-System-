"""API lifecycle records that reuse extraction and validation models."""

from datetime import UTC, datetime
from enum import Enum
from typing import Any
from uuid import UUID, uuid4

from pydantic import AwareDatetime, Field, field_validator

from app.ai_extraction.models import InvoiceExtractionResult
from app.document_processing.models import OutputModel
from app.validation.models import DocumentValidationResult, ValidationStatus


def utc_now() -> datetime:
    """Return the current timezone-aware UTC time."""
    return datetime.now(UTC)


class JobStatus(str, Enum):
    """API lifecycle independent of extraction and validation statuses."""

    QUEUED = "queued"
    PROCESSING = "processing"
    COMPLETED = "completed"
    PARTIAL_SUCCESS = "partial_success"
    FAILED = "failed"


class ProcessingStage(str, Enum):
    """Processing stages used by later API milestones."""

    DOCUMENT_PROCESSING = "document_processing"
    AI_EXTRACTION = "ai_extraction"
    FINANCIAL_VALIDATION = "financial_validation"


class SafeError(OutputModel):
    """A deliberately sanitized error code and user-facing message."""

    code: str = Field(min_length=1)
    message: str = Field(min_length=1)


class CorrectionRecord(OutputModel):
    """A future correction and its result revision."""

    revision: int = Field(ge=1)
    changed_at: AwareDatetime = Field(default_factory=utc_now)
    changes: dict[str, Any] = Field(default_factory=dict)
    invoice_index: int | None = Field(default=None, ge=0)
    line_item_indexes: list[int] = Field(default_factory=list)
    reason: str | None = None

    @field_validator("changed_at")
    @classmethod
    def normalize_time(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)


class InvoiceApprovalRecord(OutputModel):
    """One approval or invalidation event for an invoice."""

    invoice_index: int = Field(ge=0)
    revision: int = Field(ge=1)
    reviewed_revision: int = Field(ge=1)
    approved: bool
    changed_at: AwareDatetime
    reason: str


class DocumentRecord(OutputModel):
    """Document metadata and results held in process-local storage."""

    document_id: UUID = Field(default_factory=uuid4)
    batch_id: UUID
    original_filename: str = Field(min_length=1)
    stored_file_reference: str | None = None
    content_hash: str | None = None
    file_type: str | None = None
    file_size_bytes: int = Field(ge=0)
    status: JobStatus = JobStatus.QUEUED
    current_stage: ProcessingStage | None = None
    processing_attempt: int = Field(default=0, ge=0)
    created_at: AwareDatetime = Field(default_factory=utc_now)
    updated_at: AwareDatetime = Field(default_factory=utc_now)
    processing_started_at: AwareDatetime | None = None
    processing_completed_at: AwareDatetime | None = None
    error: SafeError | None = None
    original_extraction: InvoiceExtractionResult | None = None
    current_extraction: InvoiceExtractionResult | None = None
    validation_result: DocumentValidationResult | None = None
    validation_status: ValidationStatus | None = None
    result_revision: int = Field(default=0, ge=0)
    correction_history: list[CorrectionRecord] = Field(default_factory=list)
    approval_history: list[InvoiceApprovalRecord] = Field(default_factory=list)
    header_sheets: list[str] = Field(default_factory=list)
    attempt_history: list[dict[str, Any]] = Field(default_factory=list)

    @field_validator(
        "created_at", "updated_at", "processing_started_at", "processing_completed_at"
    )
    @classmethod
    def normalize_time(cls, value: datetime | None) -> datetime | None:
        return value.astimezone(UTC) if value is not None else None


class ProcessingJob(OutputModel):
    """Metadata for a future processing job."""

    job_id: UUID = Field(default_factory=uuid4)
    batch_id: UUID
    document_ids: list[UUID] = Field(default_factory=list)
    status: JobStatus = JobStatus.QUEUED
    created_at: AwareDatetime = Field(default_factory=utc_now)
    updated_at: AwareDatetime = Field(default_factory=utc_now)
    started_at: AwareDatetime | None = None
    completed_at: AwareDatetime | None = None
    is_reprocessing: bool = False

    @field_validator("created_at", "updated_at", "started_at", "completed_at")
    @classmethod
    def normalize_time(cls, value: datetime | None) -> datetime | None:
        return value.astimezone(UTC) if value is not None else None
