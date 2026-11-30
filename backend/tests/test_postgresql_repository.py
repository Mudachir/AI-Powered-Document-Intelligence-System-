"""Persistence integration tests; use only an explicitly isolated database."""

import os
from decimal import Decimal
from uuid import UUID, uuid4
from threading import Event

import pytest
import pandas as pd
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from fastapi.testclient import TestClient

from app.ai_extraction.models import InvoiceData, InvoiceExtractionResult
from app.database import models
from app.database.repository import PostgreSQLDocumentRepository
from app.database.session import session_scope
from app.document_processing.models import ProcessingStatus
from app.storage.models import DocumentRecord, JobStatus, ProcessingJob
from app.validation.pipeline import validate_documents
from app.document_processing.models import DocumentMetadata, DocumentResult
from app.document_processing.tabular_models import TabularResult
from app.main import create_app


@pytest.fixture
def repository(tmp_path):
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not configured")
    if not (make_url(url).database or "").startswith("docintel_test_"):
        pytest.fail("A separately created docintel_test_* database is required")
    repo = PostgreSQLDocumentRepository(url, tmp_path)
    yield repo
    with repo.engine.begin() as connection:
        connection.execute(text("TRUNCATE batches CASCADE"))
    repo.close()


def make_document(repo):
    record = DocumentRecord(batch_id=uuid4(), original_filename="invoice.pdf", file_type="pdf", file_size_bytes=6)
    repo.create_document(record)
    repo.store_file(record.document_id, b"%PDF-x")
    job = ProcessingJob(batch_id=record.batch_id, document_ids=[record.document_id])
    repo.create_job(job)
    record = repo.get_document(record.document_id)
    record.status = JobStatus.PROCESSING
    record.processing_attempt = 1
    repo.update_document(record)
    return record, job


def test_persists_results_and_files_across_repository_restart(repository):
    record, job = make_document(repository)
    extraction = InvoiceExtractionResult(document_id=str(record.document_id), filename=record.original_filename, file_type="pdf", status=ProcessingStatus.SUCCESS, invoices=[InvoiceData(invoice_number="001", total=Decimal("123456789.123456789"))])
    record.status = JobStatus.COMPLETED
    record.result_revision = 1
    record.original_extraction = extraction
    record.current_extraction = extraction.model_copy(deep=True)
    record.validation_result = validate_documents([extraction]).documents[0]
    record.validation_status = record.validation_result.status
    job.status = JobStatus.COMPLETED
    repository.update_batch([record], job)
    clone = PostgreSQLDocumentRepository(os.environ["TEST_DATABASE_URL"], repository.directory)
    try:
        loaded = clone.get_document(record.document_id)
        assert loaded.current_extraction.invoices[0].total == Decimal("123456789.123456789")
        assert clone.read_file(record.document_id) == b"%PDF-x"
        assert clone.get_job(job.job_id).status == JobStatus.COMPLETED
        assert any(item.document_id == record.document_id for item, _ in clone.search_snapshot())
    finally:
        clone.close()


def test_atomic_publication_rolls_back(repository):
    record, _ = make_document(repository)
    changed = repository.get_document(record.document_id)
    changed.original_filename = "changed.pdf"
    missing = changed.model_copy(deep=True)
    missing.document_id = uuid4()
    with pytest.raises(KeyError):
        repository.publish_documents([changed, missing])
    assert repository.get_document(record.document_id).original_filename == "invoice.pdf"


def test_spreadsheet_values_and_search_survive_restart(repository):
    record, _ = make_document(repository)
    frame = pd.DataFrame([["00123", Decimal("123456789.123456789"), None], ["item", Decimal("0.10"), False]], columns=["reference", "amount", "flag"], dtype=object)
    result = TabularResult(document_id=str(record.document_id), filename=record.original_filename, file_type="xlsx", status=ProcessingStatus.SUCCESS, metadata=DocumentMetadata(file_size_bytes=6), dataframes={"Sheet 1": frame})
    repository.store_processed(record.document_id, result)
    restored = repository.get_processed(record.document_id).dataframes["Sheet 1"]
    assert restored.equals(frame)
    assert "00123" in next(terms for item, terms in repository.search_snapshot() if item.document_id == record.document_id)


def test_batch_lock_coordinates_repository_instances(repository):
    other = PostgreSQLDocumentRepository(os.environ["TEST_DATABASE_URL"], repository.directory)
    batch = uuid4()
    try:
        assert repository.begin_batch_operation(batch)
        assert not other.begin_batch_operation(batch)
        assert other.begin_batch_operation(uuid4())
        repository.end_batch_operation(batch)
        assert other.begin_batch_operation(batch)
    finally:
        other.close()


def test_restart_marks_interrupted_job_failed_and_recovers_queued(repository):
    record, job = make_document(repository)
    job.status = JobStatus.PROCESSING
    repository.update_job(job)
    queued = DocumentRecord(batch_id=uuid4(), original_filename="queued.pdf", file_size_bytes=1)
    repository.create_document(queued)
    pending = ProcessingJob(batch_id=queued.batch_id, document_ids=[queued.document_id])
    repository.create_job(pending)
    recovered = repository.recover_jobs()
    assert pending.job_id in [item.job_id for item in recovered]
    assert job.job_id not in [item.job_id for item in recovered]
    assert repository.get_document(record.document_id).status == JobStatus.FAILED
    assert repository.get_document(record.document_id).error.code == "PROCESSING_INTERRUPTED"
    with session_scope(repository.factory) as session:
        attempt = session.scalar(select(models.ProcessingAttempt).where(models.ProcessingAttempt.document_id == record.document_id))
        assert attempt.status == "failed"


def test_http_upload_correction_and_restart(tmp_path, monkeypatch):
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not configured")
    if not (make_url(url).database or "").startswith("docintel_test_"):
        pytest.fail("A separately created docintel_test_* database is required")
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(tmp_path))
    done = Event()
    from app.services.processing_service import process_job

    def run(repo, job_id):
        try:
            process_job(repo, job_id)
        finally:
            done.set()

    monkeypatch.setattr("app.services.job_queue.process_job", run)
    monkeypatch.setattr("app.services.processing_service.initialize_gemini_client", lambda **kwargs: object())
    monkeypatch.setattr("app.services.processing_service.process_document", lambda filename, content, document_id: DocumentResult(document_id=document_id, filename=filename, file_type="pdf", status=ProcessingStatus.SUCCESS, metadata=DocumentMetadata(file_size_bytes=len(content))))
    monkeypatch.setattr("app.services.processing_service.extract_document", lambda result, client, **kwargs: InvoiceExtractionResult(document_id=result.document_id, filename=result.filename, file_type="pdf", status=ProcessingStatus.SUCCESS, invoices=[InvoiceData(invoice_number="PERSIST-001", supplier_name="Example", subtotal=Decimal("100"), tax=Decimal("10"), total=Decimal("130"))]))
    with TestClient(create_app()) as client:
        upload = client.post("/api/documents/upload", files={"files": ("invoice.pdf", b"%PDF-test")})
        assert upload.status_code == 202
        assert done.wait(15)
        document_id = upload.json()["documents"][0]["document_id"]
        status = client.get(f"/api/documents/{document_id}/status")
        assert status.status_code == 200 and status.json()["status"] == "completed"
        result = client.get(f"/api/documents/{document_id}/results")
        assert result.status_code == 200
        correction = client.patch(f"/api/documents/{document_id}/corrections", json={"revision": 1, "invoice_index": 0, "fields": {"total": "110.00"}, "reason": "Checked"})
        assert correction.status_code == 200
    with TestClient(create_app()) as client:
        result = client.get(f"/api/documents/{document_id}/results")
        assert result.status_code == 200
        body = result.json()
        assert body["revision"] == 2
        assert body["original_extraction"]["invoices"][0]["total"] == "130"
        assert body["extraction"]["invoices"][0]["total"] == "110.00"
        assert len(body["corrections"]) == 1
        assert client.get("/api/documents/search", params={"q": "PERSIST-001"}).json()["total"] == 1


def test_failed_document_reprocesses_with_new_attempt(tmp_path, monkeypatch):
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not configured")
    if not (make_url(url).database or "").startswith("docintel_test_"):
        pytest.fail("A separately created docintel_test_* database is required")
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(tmp_path))
    done = Event()
    calls = []
    from app.services.processing_service import process_job

    def run(repo, job_id):
        try:
            process_job(repo, job_id)
        finally:
            done.set()

    def extract(result, client, **kwargs):
        calls.append(result.document_id)
        if len(calls) == 1:
            raise RuntimeError("Controlled failure")
        return InvoiceExtractionResult(document_id=result.document_id, filename=result.filename, file_type="pdf", status=ProcessingStatus.SUCCESS, invoices=[InvoiceData(invoice_number="RETRY-001")])

    monkeypatch.setattr("app.services.job_queue.process_job", run)
    monkeypatch.setattr("app.services.processing_service.initialize_gemini_client", lambda **kwargs: object())
    monkeypatch.setattr("app.services.processing_service.process_document", lambda filename, content, document_id: DocumentResult(document_id=document_id, filename=filename, file_type="pdf", status=ProcessingStatus.SUCCESS, metadata=DocumentMetadata(file_size_bytes=len(content))))
    monkeypatch.setattr("app.services.processing_service.extract_document", extract)
    with TestClient(create_app()) as client:
        upload = client.post("/api/documents/upload", files={"files": ("retry.pdf", b"%PDF-test")})
        assert upload.status_code == 202 and done.wait(15)
        document_id = upload.json()["documents"][0]["document_id"]
        assert client.get(f"/api/documents/{document_id}/status").json()["status"] == "failed"
        done.clear()
        response = client.post(f"/api/documents/{document_id}/reprocess")
        assert response.status_code == 202
        assert response.json()["attempt"] == 2
        assert done.wait(15)
        assert client.get(f"/api/documents/{document_id}/status").json()["status"] == "completed"
        result = client.get(f"/api/documents/{document_id}/results").json()
        assert result["extraction"]["invoices"][0]["invoice_number"] == "RETRY-001"
        assert result["revision"] > 1
        record = client.app.state.repository.get_document(UUID(document_id))
        assert len(record.attempt_history) == 1
        assert len(calls) == 2
