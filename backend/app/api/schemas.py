"""Shared API response schemas."""

from typing import Literal
from uuid import UUID
from datetime import datetime

from pydantic import BaseModel
from pydantic import ConfigDict, Field, StrictStr, model_validator
from app.ai_extraction.models import InvoiceDecimal, InvoiceDate

from app.storage.models import SafeError
from app.storage.models import JobStatus
from app.storage.models import ProcessingStage, CorrectionRecord, InvoiceApprovalRecord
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
    approvals: list[InvoiceApprovalRecord] = Field(default_factory=list)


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


class InvoiceFields(BaseModel):
    model_config = ConfigDict(extra="forbid")
    invoice_number: StrictStr | None = None
    invoice_date: InvoiceDate | None = None
    supplier_name: StrictStr | None = None
    customer_name: StrictStr | None = None
    subtotal: InvoiceDecimal | None = None
    tax: InvoiceDecimal | None = None
    total: InvoiceDecimal | None = None
    currency: StrictStr | None = None


class LineItemFields(BaseModel):
    model_config = ConfigDict(extra="forbid")
    description: StrictStr | None = None
    quantity: InvoiceDecimal | None = None
    unit_price: InvoiceDecimal | None = None
    amount: InvoiceDecimal | None = None


class LineItemUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    line_item_index: int = Field(ge=0, strict=True)
    fields: LineItemFields


class CorrectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"example": {
        "revision": 1, "invoice_index": 0,
        "fields": {"subtotal": "100.00", "tax": "10.00", "total": "110.00"},
        "line_item_updates": [{"line_item_index": 0, "fields": {
            "quantity": "2", "unit_price": "50.00", "amount": "100.00"
        }}],
        "reason": "Verified against the original invoice",
    }})
    revision: int = Field(ge=1, strict=True)
    invoice_index: int = Field(ge=0, strict=True)
    fields: InvoiceFields = Field(default_factory=InvoiceFields)
    line_item_updates: list[LineItemUpdate] = Field(default_factory=list)
    reason: StrictStr = Field(min_length=1)
    approve: bool = False

    @model_validator(mode="after")
    def validate_request(self):
        if not self.reason.strip():
            raise ValueError("Correction reason cannot be blank.")
        indexes = [item.line_item_index for item in self.line_item_updates]
        if len(indexes) != len(set(indexes)):
            raise ValueError("Duplicate line item indexes.")
        return self


class CorrectionResponse(BaseModel):
    document_id: UUID
    revision: int
    status: JobStatus
    validation_status: ValidationStatus | None
    correction_count: int
    validation_issue_count: int
    affected_document_ids: list[UUID]


class ReprocessResponse(BaseModel):
    document_id: UUID
    batch_id: UUID
    job_id: UUID
    status: JobStatus
    attempt: int
