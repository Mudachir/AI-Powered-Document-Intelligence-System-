"""Central API router and health check."""

from fastapi import APIRouter, Request

from app.api.schemas import HealthResponse
from app.storage.repository import DocumentRepository
from app.api.documents import router as documents_router

router = APIRouter(prefix="/api")
router.include_router(documents_router)


def get_document_repository(request: Request) -> DocumentRepository:
    """Access the repository created for this application lifespan."""
    return request.app.state.repository


@router.get("/health", response_model=HealthResponse, tags=["health"])
def health() -> HealthResponse:
    """Report application responsiveness without external checks."""
    return HealthResponse()
