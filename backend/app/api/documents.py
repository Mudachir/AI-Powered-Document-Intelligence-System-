"""Multipart document upload endpoint."""

from typing import Annotated

from fastapi import APIRouter, File, Form, Request, UploadFile

from app.api.schemas import UploadResponse
from app.services.document_service import accept_upload

router = APIRouter(tags=["documents"])


@router.post("/documents/upload", response_model=UploadResponse, status_code=202)
async def upload_documents(
    request: Request, files: Annotated[list[UploadFile], File(...)],
    header_sheets_by_index: Annotated[str | None, Form()] = None,
) -> UploadResponse:
    """Accept a batch for background processing."""
    return await accept_upload(
        files, request.app.state.repository, request.app.state.job_queue,
        request.app.state.config, header_sheets_by_index,
    )
