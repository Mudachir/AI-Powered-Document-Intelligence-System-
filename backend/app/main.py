"""FastAPI foundation with lifespan-scoped temporary storage."""

from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.router import router
from app.config import APIConfig
from app.storage.temporary import TemporaryDocumentRepository


def create_app(config: APIConfig | None = None) -> FastAPI:
    """Create an isolated application; startup creates private temporary storage."""
    settings = config if config is not None else APIConfig()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        repository = TemporaryDocumentRepository(settings.temporary_storage_directory)
        application.state.repository = repository
        try:
            yield
        finally:
            repository.close()
            del application.state.repository

    application = FastAPI(
        title="AI-Powered Document Intelligence System",
        description="Document intelligence backend API.",
        version="0.1.0",
        lifespan=lifespan,
    )
    application.state.config = settings
    application.include_router(router)

    @application.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, error: StarletteHTTPException) -> JSONResponse:
        """Return a sanitized, consistent representation for HTTP errors."""
        return JSONResponse(
            status_code=error.status_code,
            content={"error": {"code": f"HTTP_{error.status_code}",
                               "message": "Request could not be completed."}},
            headers=error.headers,
        )

    @application.exception_handler(RequestValidationError)
    async def validation_error(request: Request, error: RequestValidationError) -> JSONResponse:
        """Avoid including user input in request validation errors."""
        return JSONResponse(
            status_code=422,
            content={"error": {"code": "INVALID_REQUEST",
                               "message": "Request validation failed."}},
        )

    return application


app = create_app()
