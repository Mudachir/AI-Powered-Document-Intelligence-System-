"""Shared API response schemas."""

from typing import Literal
from uuid import UUID
from datetime import datetime

from pydantic import BaseModel

from app.storage.models import SafeError
from app.storage.models import JobStatus
from app.storage.models import ProcessingStage, CorrectionRecord
from app.ai_extraction.models import InvoiceExtractionResult
from app.validation.models import DocumentValidationResult, ValidationStatus


class HealthResponse(BaseModel):
    """Application responsiveness response."""

    status: Literal["ok"] = "ok"


class ErrorResponse(BaseModel):
    """A consistent wrapper for sanitized API errors."""

    error: SafeError


class UploadedDocument(BaseModel):
    """Accepted document identity and initial lifecycle status."""

    document_id: UUID
    filename: str
    status: JobStatus = JobStatus.QUEUED


class UploadResponse(BaseModel):
    """Accepted upload batch and job identities."""

    batch_id: UUID
    job_id: UUID
    total_documents: int
    documents: list[UploadedDocument]


class DocumentStatusResponse(BaseModel):
    document_id: UUID
    batch_id: UUID
    filename: str
    file_type: str | None
    status: JobStatus
    stage: ProcessingStage | None
    attempt: int
    validation_status: ValidationStatus | None
    created_at: datetime
    started_at: datetime | None
    updated_at: datetime
    completed_at: datetime | None
    error: SafeError | None


class DocumentResultsResponse(BaseModel):
    document_id: UUID
    batch_id: UUID
    filename: str
    status: JobStatus
    validation_status: ValidationStatus | None
    revision: int
    original_extraction: InvoiceExtractionResult | None
    extraction: InvoiceExtractionResult | None
    validation: DocumentValidationResult | None
    corrections: list[CorrectionRecord]


class SearchDocument(BaseModel):
    document_id: UUID
    batch_id: UUID
    filename: str
    file_type: str | None
    file_size: int
    status: JobStatus
    validation_status: ValidationStatus | None
    invoice_count: int
    validation_issue_count: int
    attempt: int
    created_at: datetime
    updated_at: datetime


class SearchResponse(BaseModel):
    total: int
    limit: int
    offset: int
    documents: list[SearchDocument]
