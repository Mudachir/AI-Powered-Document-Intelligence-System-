"""Multipart document upload endpoint."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, Form, Query, Request, UploadFile
from pydantic import WithJsonSchema

from app.api.schemas import UploadResponse, DocumentStatusResponse, DocumentResultsResponse, SearchResponse
from app.services.document_service import accept_upload
from app.services.document_queries import document_status, document_results, search_documents
from app.storage.models import JobStatus
from app.validation.models import ValidationStatus
from app.api.schemas import CorrectionRequest, CorrectionResponse, ReprocessResponse
from app.services.correction_service import correct_document
from app.services.reprocessing_service import reprocess_document

router = APIRouter(tags=["documents"])

# Swagger UI 5 still renders OpenAPI 3.1 contentMediaType array items as text.
SwaggerUploadFile = Annotated[UploadFile, WithJsonSchema({"type": "string", "format": "binary"})]


@router.patch("/documents/{document_id}/corrections", response_model=CorrectionResponse)
def correct(request: Request, document_id: UUID, correction: CorrectionRequest) -> CorrectionResponse:
    """Apply an explicit revision-checked invoice correction."""
    return correct_document(request.app.state.repository, document_id, correction)


@router.post("/documents/{document_id}/reprocess", response_model=ReprocessResponse, status_code=202)
async def reprocess(request: Request, document_id: UUID) -> ReprocessResponse:
    """Schedule an eligible document for another processing attempt."""
    return await reprocess_document(request.app.state.repository, request.app.state.job_queue, document_id)


@router.get("/documents/search", response_model=SearchResponse)
def search(
    request: Request, q: str | None = None, file_type: str | None = None,
    status: JobStatus | None = None, validation_status: ValidationStatus | None = None,
    batch_id: UUID | None = None, limit: Annotated[int | None, Query(ge=1)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> SearchResponse:
    """Search stored document content and current extraction results."""
    config = request.app.state.config
    return search_documents(
        request.app.state.repository, q=q, file_type=file_type, status=status,
        validation_status=validation_status, batch_id=batch_id,
        limit=limit if limit is not None else config.default_search_page_size,
        offset=offset, max_limit=config.max_search_page_size,
    )


@router.get("/documents/{document_id}/status", response_model=DocumentStatusResponse)
def status_document(request: Request, document_id: UUID) -> DocumentStatusResponse:
    """Return lightweight processing status for a document."""
    return document_status(request.app.state.repository, document_id)


@router.get("/documents/{document_id}/results", response_model=DocumentResultsResponse)
def results_document(request: Request, document_id: UUID) -> DocumentResultsResponse:
    """Return available extraction and validation results for a document."""
    return document_results(request.app.state.repository, document_id)


@router.post("/documents/upload", response_model=UploadResponse, status_code=202)
async def upload_documents(
    request: Request, files: Annotated[list[SwaggerUploadFile], File(...)],
    header_sheets_by_index: Annotated[
        str | None, WithJsonSchema({"type": "string", "default": ""}), Form()
    ] = "",
) -> UploadResponse:
    """Accept a batch for background processing."""
    return await accept_upload(
        files, request.app.state.repository, request.app.state.job_queue,
        request.app.state.config, header_sheets_by_index,
    )
