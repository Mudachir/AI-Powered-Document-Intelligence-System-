"""Shared API response schemas."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from app.storage.models import SafeError
from app.storage.models import JobStatus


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
