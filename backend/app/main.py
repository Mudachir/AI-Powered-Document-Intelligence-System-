"""FastAPI application with lifespan-scoped repository and worker."""

from contextlib import asynccontextmanager
from collections.abc import AsyncIterator
from pathlib import Path
import os
import asyncio

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.router import router
from app.config import APIConfig
from app.storage.temporary import TemporaryDocumentRepository
from app.database.repository import PostgreSQLDocumentRepository
from app.services.job_queue import JobQueue
from app.api.errors import OperationError
from app.services.search_indexing import SemanticIndexScheduler


class UploadBodyLimit:
    """Bound incoming multipart bytes before Starlette spools uploaded files."""

    def __init__(self, app, maximum: int):
        self.app = app
        self.maximum = maximum

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] != "/api/documents/upload":
            await self.app(scope, receive, send)
            return
        received = 0

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.maximum:
                    raise StarletteHTTPException(status_code=413)
            return message

        await self.app(scope, limited_receive, send)


def create_app(config: APIConfig | None = None) -> FastAPI:
    """Use PostgreSQL normally; an explicit temporary directory isolates tests."""
    settings = config if config is not None else APIConfig()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        if settings.temporary_storage_directory is not None:
            repository = TemporaryDocumentRepository(settings.temporary_storage_directory)
            recovered = []
        else:
            directory = Path(os.environ.get("DOCUMENT_STORAGE_DIR", str(Path(__file__).resolve().parents[2] / "uploads" / "documents")))
            repository = PostgreSQLDocumentRepository(os.environ.get("DATABASE_URL"), directory)
            try:
                recovered = repository.recover_jobs()
            except Exception:
                repository.close()
                raise
        application.state.repository = repository
        indexer = SemanticIndexScheduler(repository)
        application.state.semantic_indexer = indexer
        queue = JobQueue(repository, settings.max_queued_batch_jobs,
                         settings.max_concurrent_processing_workers, indexer)
        application.state.job_queue = queue
        try:
            indexer.request()
            for job in recovered:
                if job.is_reprocessing and not repository.begin_batch_operation(job.batch_id):
                    raise RuntimeError("Could not resume reprocessing batch.")
                await queue.queue.put(job.job_id)
                queue.scheduled.add(job.job_id)
            yield
        finally:
            await queue.close()
            await asyncio.to_thread(indexer.close)
            repository.close()
            del application.state.job_queue
            del application.state.repository
            del application.state.semantic_indexer

    application = FastAPI(
        title="AI-Powered Document Intelligence System",
        description="Document intelligence backend API.",
        version="0.1.0",
        lifespan=lifespan,
    )
    application.state.config = settings
    application.include_router(router)
    # Multipart boundaries and headers need space in addition to file bytes.
    application.add_middleware(
        UploadBodyLimit,
        maximum=settings.max_total_upload_size + 1024 * 1024
        + settings.max_files_per_upload * 64 * 1024,
    )

    @application.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, error: StarletteHTTPException) -> JSONResponse:
        """Return a sanitized, consistent representation for HTTP errors."""
        if isinstance(error, OperationError):
            return JSONResponse(status_code=error.status_code, content={"error": {
                "code": error.code, "message": error.safe_message
            }})
        status = error.status_code
        if (
            request.url.path == "/api/documents/upload"
            and status == 400
            and str(error.detail).startswith("Too many files.")
        ):
            status = 413
        return JSONResponse(
            status_code=status,
            content={"error": {"code": f"HTTP_{status}",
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

    @application.exception_handler(Exception)
    async def unexpected_error(request: Request, error: Exception) -> JSONResponse:
        """Keep unexpected errors and filesystem details out of responses."""
        return JSONResponse(
            status_code=500,
            content={"error": {"code": "INTERNAL_ERROR",
                               "message": "Request could not be completed."}},
        )

    return application


app = create_app()
