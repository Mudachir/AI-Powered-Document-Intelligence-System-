"""Test the API foundation and temporary storage isolation."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.ai_extraction.models import InvoiceData, InvoiceExtractionResult
from app.api.router import get_document_repository
from app.config import APIConfig
from app.document_processing.models import ProcessingStatus
from app.main import create_app
from app.storage.models import (
    CorrectionRecord,
    DocumentRecord,
    JobStatus,
    ProcessingJob,
    ProcessingStage,
)
from app.storage.temporary import TemporaryDocumentRepository


def document(batch_id=None, filename="invoice.pdf") -> DocumentRecord:
    return DocumentRecord(
        batch_id=batch_id or uuid4(), original_filename=filename, file_size_bytes=4
    )


@pytest.fixture
def repository(tmp_path: Path):
    repo = TemporaryDocumentRepository(tmp_path)
    yield repo
    repo.close()


def test_api_defaults_and_valid_custom_settings(tmp_path: Path) -> None:
    config = APIConfig()
    assert (config.max_files_per_upload, config.max_file_size,
            config.max_total_upload_size) == (10, 100 * 1024**2, 250 * 1024**2)
    assert (config.max_queued_batch_jobs, config.max_concurrent_processing_workers) == (10, 1)
    assert (config.default_search_page_size, config.max_search_page_size) == (20, 100)
    assert config.temporary_storage_directory is None
    assert APIConfig(temporary_storage_directory=tmp_path).temporary_storage_directory == tmp_path


@pytest.mark.parametrize("name", [
    "max_files_per_upload", "max_file_size", "max_total_upload_size",
    "max_queued_batch_jobs", "max_concurrent_processing_workers",
    "default_search_page_size", "max_search_page_size",
])
def test_nonpositive_settings_are_rejected(name: str) -> None:
    with pytest.raises(ValueError):
        APIConfig(**{name: 0})
    with pytest.raises(ValueError):
        APIConfig(**{name: True})


def test_inconsistent_limits_are_rejected() -> None:
    with pytest.raises(ValueError, match="file size"):
        APIConfig(max_file_size=1000, max_total_upload_size=999)
    with pytest.raises(ValueError, match="page size"):
        APIConfig(default_search_page_size=101, max_search_page_size=100)


def test_models_validate_ids_timestamps_and_state() -> None:
    batch = uuid4()
    record = document(batch)
    job = ProcessingJob(batch_id=batch, document_ids=[record.document_id])
    assert record.created_at.utcoffset().total_seconds() == 0
    assert job.created_at.utcoffset().total_seconds() == 0
    assert record.status == job.status == JobStatus.QUEUED
    assert record.current_stage is None
    assert ProcessingStage.AI_EXTRACTION.value == "ai_extraction"
    with pytest.raises(ValidationError):
        DocumentRecord(batch_id="../unsafe", original_filename="x", file_size_bytes=0)
    with pytest.raises(ValidationError):
        DocumentRecord(batch_id=batch, original_filename="x", file_size_bytes=-1)
    with pytest.raises(ValidationError):
        ProcessingJob(batch_id=batch, created_at=datetime(2024, 1, 1))
    job = ProcessingJob(batch_id=batch, created_at=datetime(
        2024, 1, 1, tzinfo=timezone(timedelta(hours=6))
    ))
    assert job.created_at.utcoffset().total_seconds() == 0


def test_document_operations_batch_lookup_and_independent_copies(repository) -> None:
    batch = uuid4()
    first = document(batch)
    second = document(batch)
    third = document()
    repository.create_document(first)
    repository.create_document(second)
    repository.create_document(third)
    assert [item.document_id for item in repository.get_batch_documents(batch)] == [
        first.document_id, second.document_id
    ]
    first.correction_history.append(CorrectionRecord(revision=1, changes={"x": [1]}))
    assert repository.get_document(first.document_id).correction_history == []
    updated = repository.update_document(first)
    updated.correction_history[0].changes["x"].append(2)
    assert repository.get_document(first.document_id).correction_history[0].changes == {"x": [1]}
    repository.list_documents()[0].original_filename = "changed.pdf"
    assert repository.get_document(first.document_id).original_filename == "invoice.pdf"
    with pytest.raises(ValueError, match="already exists"):
        repository.create_document(first)
    with pytest.raises(KeyError):
        repository.get_document(uuid4())
    with pytest.raises(KeyError):
        repository.update_document(document())


def test_stored_nested_extraction_results_are_isolated(repository) -> None:
    record = document()
    record.original_extraction = InvoiceExtractionResult(
        document_id=str(record.document_id), filename=record.original_filename,
        status=ProcessingStatus.SUCCESS, invoices=[InvoiceData(invoice_number="001")],
    )
    repository.create_document(record)
    record.original_extraction.invoices[0].invoice_number = "changed"
    retrieved = repository.get_document(record.document_id)
    assert retrieved.original_extraction.invoices[0].invoice_number == "001"
    retrieved.original_extraction.invoices.clear()
    assert len(repository.get_document(record.document_id).original_extraction.invoices) == 1


def test_job_operations_and_unknown_ids(repository) -> None:
    job = ProcessingJob(batch_id=uuid4(), document_ids=[uuid4()])
    repository.create_job(job)
    job.document_ids.clear()
    stored = repository.get_job(job.job_id)
    assert len(stored.document_ids) == 1
    stored.status = JobStatus.PROCESSING
    assert repository.update_job(stored).status == JobStatus.PROCESSING
    with pytest.raises(ValueError):
        repository.create_job(stored)
    with pytest.raises(KeyError):
        repository.get_job(uuid4())
    with pytest.raises(KeyError):
        repository.update_job(ProcessingJob(batch_id=uuid4()))


def test_file_paths_are_uuid_only_and_never_overwritten(repository, tmp_path: Path) -> None:
    record = document(filename="../../outside.txt")
    repository.create_document(record)
    assert repository.store_file(record.document_id, b"data") == str(record.document_id)
    assert repository.read_file(record.document_id) == b"data"
    assert not (tmp_path / "outside.txt").exists()
    with pytest.raises(FileExistsError):
        repository.store_file(record.document_id, b"overwrite")
    assert repository.read_file(record.document_id) == b"data"
    with pytest.raises(ValueError):
        repository.read_file("../../outside.txt")
    with pytest.raises(KeyError):
        repository.store_file(uuid4(), b"data")


def test_cleanup_only_removes_repository_directory(tmp_path: Path) -> None:
    unrelated = tmp_path / "keep.txt"
    unrelated.write_text("keep")
    repo = TemporaryDocumentRepository(tmp_path)
    private = repo.directory
    record = document()
    repo.create_document(record)
    repo.store_file(record.document_id, b"data")
    repo.close()
    repo.close()
    assert not private.exists()
    assert unrelated.read_text() == "keep"
    with pytest.raises(RuntimeError, match="closed"):
        repo.list_documents()


def test_concurrent_creation_and_defensive_reads(repository) -> None:
    batch = uuid4()
    records = [document(batch, f"{index}.pdf") for index in range(80)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(repository.create_document, records))
        copies = list(pool.map(repository.get_document, [item.document_id for item in records]))
    assert len(repository.get_batch_documents(batch)) == len(copies) == 80
    assert len({item.document_id for item in copies}) == 80


def test_application_lifespan_health_docs_and_openapi(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    app = create_app(APIConfig(temporary_storage_directory=tmp_path))
    assert app.title and app.version
    assert not hasattr(app.state, "repository")
    with TestClient(app) as client:
        private = app.state.repository.directory
        assert private.exists()
        response = client.get("/api/health")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}
        assert client.get("/docs").status_code == 200
        assert client.get("/redoc").status_code == 200
        schema = client.get("/openapi.json")
        assert schema.status_code == 200
        assert "/api/health" in schema.json()["paths"]
        missing = client.get("/api/missing")
        assert missing.status_code == 404
        assert missing.json() == {"error": {
            "code": "HTTP_404", "message": "Request could not be completed."
        }}
    assert not private.exists()
    assert not hasattr(app.state, "repository")


def test_application_instances_and_lifespans_are_isolated(tmp_path: Path) -> None:
    config = APIConfig(temporary_storage_directory=tmp_path)
    first, second = create_app(config), create_app(config)
    with TestClient(first), TestClient(second):
        first_repo, second_repo = first.state.repository, second.state.repository
        assert first_repo.directory != second_repo.directory
        first_repo.create_document(document())
        assert len(first_repo.list_documents()) == 1
        assert second_repo.list_documents() == []
        first_path, second_path = first_repo.directory, second_repo.directory
    assert not first_path.exists() and not second_path.exists()
    with TestClient(first):
        assert first.state.repository.list_documents() == []
        assert first.state.repository.directory != first_path


def test_repository_dependency_uses_request_application(tmp_path: Path) -> None:
    from types import SimpleNamespace

    app = create_app(APIConfig(temporary_storage_directory=tmp_path))
    with TestClient(app):
        assert get_document_repository(SimpleNamespace(app=app)) is app.state.repository


def test_request_validation_error_uses_sanitized_envelope(tmp_path: Path) -> None:
    app = create_app(APIConfig(temporary_storage_directory=tmp_path))

    @app.get("/test-validation")
    def validate_parameter(value: int) -> dict[str, int]:
        return {"value": value}

    with TestClient(app) as client:
        response = client.get("/test-validation", params={"value": "secret-input"})
    assert response.status_code == 422
    assert response.json() == {"error": {
        "code": "INVALID_REQUEST", "message": "Request validation failed."
    }}
    assert "secret-input" not in response.text


def test_competing_writes_do_not_overwrite_original(repository) -> None:
    record = document()
    repository.create_document(record)

    def write(value: bytes) -> bool:
        try:
            repository.store_file(record.document_id, value)
        except FileExistsError:
            return False
        return True

    values = [bytes([index]) for index in range(16)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(write, values))
    assert sum(outcomes) == 1
    assert repository.read_file(record.document_id) == values[outcomes.index(True)]
