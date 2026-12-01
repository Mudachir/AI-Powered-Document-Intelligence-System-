"""Persistence integration tests; use only an explicitly isolated database."""

import os
from decimal import Decimal
from datetime import UTC, date, datetime
from uuid import UUID, uuid4
from threading import Event
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from pathlib import Path

import pytest
import pandas as pd
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from fastapi.testclient import TestClient

from app.ai_extraction.models import InvoiceData, InvoiceExtractionResult, InvoiceLineItem
from app.database import models
from app.database.repository import PostgreSQLDocumentRepository
from app.database.session import session_scope
from app.document_processing.models import ProcessingStatus
from app.storage.models import DocumentRecord, JobStatus, ProcessingJob
from app.validation.pipeline import validate_documents
from app.document_processing.models import DocumentMetadata, DocumentResult, PageResult
from app.document_processing.tabular_models import TabularResult
from app.main import create_app
from app.services.search_indexing import index_document
from app.api.schemas import CorrectionRequest
from app.services.correction_service import correct_document
from app.services.document_queries import search_documents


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
    total, results = repository.search_page(keyword="00123", file_type=None, status=None,
        validation_status=None, batch_id=record.batch_id, limit=20, offset=0)
    assert total == 1 and results[0].document_id == record.document_id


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


def test_semantic_chunks_are_persisted_and_failure_preserves_prior_rows(repository):
    record, job = make_document(repository)
    result = DocumentResult(document_id=str(record.document_id), filename=record.original_filename,
        file_type="pdf", status=ProcessingStatus.SUCCESS, metadata=DocumentMetadata(file_size_bytes=6),
        pages=[PageResult(page_number=1, status=ProcessingStatus.SUCCESS, text="Invoice ABC")])
    repository.store_processed(record.document_id, result)
    repository.update_batch([duplicate_result(record, "Example", "A")], job)
    assert index_document(repository, record.document_id, embed=lambda _: [0.1] * 768) == 2
    with session_scope(repository.factory) as session:
        chunk = session.scalar(select(models.SearchChunk).join(models.ProcessingAttempt).where(models.ProcessingAttempt.document_id == record.document_id))
        assert chunk.content.endswith("Invoice ABC")
        assert chunk.sources[0]["page_numbers"] == [1]
        assert len(chunk.embedding) == 768
    def fail(_):
        raise RuntimeError("controlled failure")
    with pytest.raises(RuntimeError):
        index_document(repository, record.document_id, embed=fail)
    with session_scope(repository.factory) as session:
        assert len(session.scalars(select(models.SearchChunk).join(models.ProcessingAttempt).where(models.ProcessingAttempt.document_id == record.document_id)).all()) == 2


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


def duplicate_result(record, supplier, number):
    extraction = InvoiceExtractionResult(
        document_id=str(record.document_id), filename=record.original_filename,
        file_type="pdf", status=ProcessingStatus.SUCCESS,
        invoices=[InvoiceData(invoice_number=number, supplier_name=supplier)],
    )
    record.original_extraction = extraction.model_copy(deep=True)
    record.current_extraction = extraction
    record.validation_result = validate_documents([extraction]).documents[0]
    record.validation_status = record.validation_result.status
    record.status = JobStatus.COMPLETED
    record.result_revision = 1
    return record


def duplicate_issues(record):
    return [issue for invoice in record.validation_result.invoices for issue in invoice.issues
            if issue.code.value == "DUPLICATE_INVOICE"]


def test_cross_batch_duplicates_and_correction_resolution(repository):
    first, first_job = make_document(repository)
    second, second_job = make_document(repository)
    repository.update_batch([duplicate_result(first, " Example  Corp ", " INV-001 ")], first_job)
    repository.update_batch([duplicate_result(second, "example corp", "inv-001")], second_job)
    first = repository.get_document(first.document_id)
    second = repository.get_document(second.document_id)
    assert len(duplicate_issues(first)) == len(duplicate_issues(second)) == 1
    assert first.result_revision == 2
    assert second.result_revision == 1
    assert str(second.document_id) in duplicate_issues(first)[0].message
    response = correct_document(repository, second.document_id, CorrectionRequest(
        revision=second.result_revision, invoice_index=0,
        fields={"invoice_number": "OTHER"}, reason="Verified reference"))
    assert set(response.affected_document_ids) == {first.document_id, second.document_id}
    first = repository.get_document(first.document_id)
    second = repository.get_document(second.document_id)
    assert not duplicate_issues(first) and not duplicate_issues(second)
    assert first.result_revision == 3 and second.result_revision == 2
    assert first.original_extraction.invoices[0].invoice_number == " INV-001 "


def test_concurrent_cross_batch_publications_flag_both(repository):
    first, first_job = make_document(repository)
    second, second_job = make_document(repository)
    first = duplicate_result(first, "Same", "123")
    second = duplicate_result(second, " same ", "123")
    barrier = Barrier(2)
    def publish(record, job):
        barrier.wait(timeout=10)
        repository.update_batch([record], job)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(publish, first, first_job), pool.submit(publish, second, second_job)]
        for future in futures:
            future.result(timeout=20)
    assert len(duplicate_issues(repository.get_document(first.document_id))) == 1
    assert len(duplicate_issues(repository.get_document(second.document_id))) == 1


def test_concurrent_corrections_cannot_miss_duplicate(repository, monkeypatch):
    first, first_job = make_document(repository)
    second, second_job = make_document(repository)
    repository.update_batch([duplicate_result(first, "Example", "A")], first_job)
    repository.update_batch([duplicate_result(second, "Example", "B")], second_job)
    barrier = Barrier(2)
    original = repository.publish_correction

    def publish(records, expected):
        barrier.wait(timeout=10)
        return original(records, expected)

    monkeypatch.setattr(repository, "publish_correction", publish)
    def correct(document_id):
        return correct_document(repository, document_id, CorrectionRequest(
            revision=1, invoice_index=0, fields={"invoice_number": "MATCH"}, reason="Checked"))
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(correct, first.document_id), pool.submit(correct, second.document_id)]
        for future in futures:
            future.result(timeout=20)
    assert len(duplicate_issues(repository.get_document(first.document_id))) == 1
    assert len(duplicate_issues(repository.get_document(second.document_id))) == 1


def test_missing_identity_and_historical_snapshots_do_not_match(repository):
    first, first_job = make_document(repository)
    second, second_job = make_document(repository)
    repository.update_batch([duplicate_result(first, "Example", "A")], first_job)
    repository.update_batch([duplicate_result(second, None, "A")], second_job)
    assert not duplicate_issues(repository.get_document(first.document_id))
    assert not duplicate_issues(repository.get_document(second.document_id))
    first = repository.get_document(first.document_id)
    correct_document(repository, first.document_id, CorrectionRequest(
        revision=first.result_revision, invoice_index=0,
        fields={"invoice_number": "B"}, reason="Verified"))
    second = repository.get_document(second.document_id)
    correct_document(repository, second.document_id, CorrectionRequest(
        revision=second.result_revision, invoice_index=0,
        fields={"supplier_name": "Example"}, reason="Verified"))
    assert not duplicate_issues(repository.get_document(first.document_id))
    assert not duplicate_issues(repository.get_document(second.document_id))


def test_reprocessing_publication_removes_obsolete_cross_batch_duplicate(repository):
    first, first_job = make_document(repository)
    second, second_job = make_document(repository)
    repository.update_batch([duplicate_result(first, "Example", "A")], first_job)
    repository.update_batch([duplicate_result(second, "Example", "A")], second_job)
    second = repository.get_document(second.document_id)
    second.status = JobStatus.PARTIAL_SUCCESS
    repository.update_document(second)
    new_job = ProcessingJob(batch_id=second.batch_id, document_ids=[second.document_id], is_reprocessing=True)
    second.processing_attempt = 2
    second.status = JobStatus.QUEUED
    repository.admit_reprocessing(new_job, second)
    second = repository.get_document(second.document_id)
    old_revision = second.result_revision
    second = duplicate_result(second, "Example", "B")
    second.result_revision = old_revision + 1
    repository.update_batch([second], new_job, expected_revisions={second.document_id: old_revision})
    first = repository.get_document(first.document_id)
    second = repository.get_document(second.document_id)
    assert not duplicate_issues(first) and not duplicate_issues(second)
    assert first.result_revision == 3 and second.result_revision == old_revision + 1


def test_http_reprocess_reconciles_cross_batch_duplicates(tmp_path, monkeypatch):
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not configured")
    if not (make_url(url).database or "").startswith("docintel_test_"):
        pytest.fail("A separately created docintel_test_* database is required")
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(tmp_path))
    done = Event()
    attempts = {}
    from app.services.processing_service import process_job

    def run(repo, job_id):
        try:
            process_job(repo, job_id)
        finally:
            done.set()

    def extract(result, client, **kwargs):
        attempts[result.document_id] = attempts.get(result.document_id, 0) + 1
        retry = result.filename == "second.pdf" and attempts[result.document_id] == 1
        number = "A" if attempts[result.document_id] == 1 else "B"
        return InvoiceExtractionResult(document_id=result.document_id, filename=result.filename,
            file_type="pdf", status=ProcessingStatus.PARTIAL_SUCCESS if retry else ProcessingStatus.SUCCESS,
            invoices=[InvoiceData(invoice_number=number, supplier_name="Example")])

    monkeypatch.setattr("app.services.job_queue.process_job", run)
    monkeypatch.setattr("app.services.processing_service.initialize_gemini_client", lambda **kwargs: object())
    monkeypatch.setattr("app.services.processing_service.process_document", lambda filename, content, document_id: DocumentResult(document_id=document_id, filename=filename, file_type="pdf", status=ProcessingStatus.SUCCESS, metadata=DocumentMetadata(file_size_bytes=len(content))))
    monkeypatch.setattr("app.services.processing_service.extract_document", extract)
    with TestClient(create_app()) as client:
        first = client.post("/api/documents/upload", files={"files": ("first.pdf", b"%PDF-test")})
        assert first.status_code == 202 and done.wait(15)
        first_id = first.json()["documents"][0]["document_id"]
        done.clear()
        second = client.post("/api/documents/upload", files={"files": ("second.pdf", b"%PDF-test")})
        assert second.status_code == 202 and done.wait(15)
        second_id = second.json()["documents"][0]["document_id"]
        assert client.get(f"/api/documents/{second_id}/status").json()["status"] == "partial_success"
        assert any(issue["code"] == "DUPLICATE_INVOICE" for issue in client.get(f"/api/documents/{first_id}/results").json()["validation"]["invoices"][0]["issues"])
        done.clear()
        assert client.post(f"/api/documents/{second_id}/reprocess").status_code == 202
        assert done.wait(15)
        first_result = client.get(f"/api/documents/{first_id}/results").json()
        second_result = client.get(f"/api/documents/{second_id}/results").json()
        assert not any(issue["code"] == "DUPLICATE_INVOICE" for issue in first_result["validation"]["invoices"][0]["issues"])
        assert not any(issue["code"] == "DUPLICATE_INVOICE" for issue in second_result["validation"]["invoices"][0]["issues"])
        assert second_result["extraction"]["invoices"][0]["invoice_number"] == "B"


def test_approval_persists_and_duplicate_invalidates_it(repository):
    first, job = make_document(repository)
    first = duplicate_result(first, "Example", "APP-1")
    invoice = first.current_extraction.invoices[0]
    invoice.invoice_date = date(2026, 1, 1)
    invoice.customer_name = "Customer"
    invoice.subtotal, invoice.tax, invoice.total = Decimal("10"), Decimal("1"), Decimal("11")
    invoice.currency = "USD"
    invoice.line_items = [InvoiceLineItem(description="Item", quantity=Decimal("1"), unit_price=Decimal("10"), amount=Decimal("10"))]
    other_invoice = invoice.model_copy(deep=True)
    other_invoice.invoice_number = "APP-2"
    first.current_extraction.invoices.append(other_invoice)
    first.original_extraction = first.current_extraction.model_copy(deep=True)
    first.validation_result = validate_documents([first.current_extraction]).documents[0]
    first.validation_status = first.validation_result.status
    assert first.validation_status.value == "valid"
    repository.update_batch([first], job)
    response = correct_document(repository, first.document_id, CorrectionRequest(revision=1, invoice_index=0, reason="Reviewed", approve=True))
    assert response.revision == 2
    assert repository.get_document(first.document_id).approval_history[-1].approved
    other = PostgreSQLDocumentRepository(os.environ["TEST_DATABASE_URL"], repository.directory)
    try:
        assert other.get_document(first.document_id).approval_history[-1].approved
    finally:
        other.close()
    correct_document(repository, first.document_id, CorrectionRequest(
        revision=2, invoice_index=1, fields={"invoice_number": "APP-3"}, reason="Checked"))
    assert repository.get_document(first.document_id).approval_history[-1].approved
    second, second_job = make_document(repository)
    repository.update_batch([duplicate_result(second, "example", "app-1")], second_job)
    first = repository.get_document(first.document_id)
    assert [event.approved for event in first.approval_history] == [True, False]
    assert first.approval_history[-1].revision == first.result_revision
    with pytest.raises(Exception) as error:
        correct_document(repository, first.document_id, CorrectionRequest(revision=first.result_revision, invoice_index=0, reason="Reviewed", approve=True))
    assert getattr(error.value, "code", None) == "APPROVAL_BLOCKED"
    second = repository.get_document(second.document_id)
    correct_document(repository, second.document_id, CorrectionRequest(revision=second.result_revision, invoice_index=0, fields={"invoice_number": "different"}, reason="Checked"))
    first = repository.get_document(first.document_id)
    correct_document(repository, first.document_id, CorrectionRequest(revision=first.result_revision, invoice_index=0, reason="Reviewed again", approve=True))
    first = repository.get_document(first.document_id)
    correct_document(repository, first.document_id, CorrectionRequest(revision=first.result_revision, invoice_index=0, fields={"total": "12"}, reason="Checked"))
    first = repository.get_document(first.document_id)
    assert [event.approved for event in first.approval_history] == [True, False, True, False]


def test_reprocessing_retains_and_invalidates_approval_history(repository):
    record, job = make_document(repository)
    record = duplicate_result(record, "Example", "A")
    invoice = record.current_extraction.invoices[0]
    invoice.invoice_date, invoice.customer_name, invoice.currency = date(2026, 1, 1), "Customer", "USD"
    invoice.subtotal, invoice.tax, invoice.total = Decimal("10"), Decimal("1"), Decimal("11")
    invoice.line_items = [InvoiceLineItem(description="Item", quantity=Decimal("1"), unit_price=Decimal("10"), amount=Decimal("10"))]
    record.original_extraction = record.current_extraction.model_copy(deep=True)
    record.validation_result = validate_documents([record.current_extraction]).documents[0]
    record.validation_status = record.validation_result.status
    repository.update_batch([record], job)
    correct_document(repository, record.document_id, CorrectionRequest(revision=1, invoice_index=0, reason="Reviewed", approve=True))
    record = repository.get_document(record.document_id)
    record.status = JobStatus.PARTIAL_SUCCESS
    repository.update_document(record)
    new_job = ProcessingJob(batch_id=record.batch_id, document_ids=[record.document_id], is_reprocessing=True)
    record.status, record.processing_attempt = JobStatus.QUEUED, 2
    repository.admit_reprocessing(new_job, record)
    record = repository.get_document(record.document_id)
    old_revision = record.result_revision
    record.current_extraction.invoices[0].invoice_number = "B"
    record.original_extraction = record.current_extraction.model_copy(deep=True)
    record.validation_result = validate_documents([record.current_extraction]).documents[0]
    record.validation_status = record.validation_result.status
    record.status = JobStatus.COMPLETED
    record.result_revision += 1
    repository.update_batch([record], new_job, expected_revisions={record.document_id: old_revision})
    history = repository.get_document(record.document_id).approval_history
    assert [event.approved for event in history] == [True, False]
    assert history[0].reviewed_revision == 2


def test_http_approval_only_and_stale_revision(tmp_path, monkeypatch):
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

    invoice = InvoiceData(invoice_number="HTTP-APPROVAL", invoice_date=date(2026, 1, 1), supplier_name="Supplier", customer_name="Customer", subtotal=Decimal("10"), tax=Decimal("1"), total=Decimal("11"), currency="USD", line_items=[InvoiceLineItem(description="Item", quantity=Decimal("1"), unit_price=Decimal("10"), amount=Decimal("10"))])
    monkeypatch.setattr("app.services.job_queue.process_job", run)
    monkeypatch.setattr("app.services.processing_service.initialize_gemini_client", lambda **kwargs: object())
    monkeypatch.setattr("app.services.processing_service.process_document", lambda filename, content, document_id: DocumentResult(document_id=document_id, filename=filename, file_type="pdf", status=ProcessingStatus.SUCCESS, metadata=DocumentMetadata(file_size_bytes=len(content))))
    monkeypatch.setattr("app.services.processing_service.extract_document", lambda result, client, **kwargs: InvoiceExtractionResult(document_id=result.document_id, filename=result.filename, file_type="pdf", status=ProcessingStatus.SUCCESS, invoices=[invoice]))
    with TestClient(create_app()) as client:
        upload = client.post("/api/documents/upload", files={"files": ("approval.pdf", b"%PDF-test")})
        assert upload.status_code == 202 and done.wait(15)
        document_id = upload.json()["documents"][0]["document_id"]
        payload = {"revision": 1, "invoice_index": 0, "reason": "Reviewed", "approve": True}
        response = client.patch(f"/api/documents/{document_id}/corrections", json=payload)
        assert response.status_code == 200 and response.json()["revision"] == 2
        assert client.patch(f"/api/documents/{document_id}/corrections", json=payload).status_code == 409
    with TestClient(create_app()) as client:
        result = client.get(f"/api/documents/{document_id}/results")
        assert result.status_code == 200
        assert result.json()["approvals"][-1]["approved"] is True
        assert result.json()["approvals"][-1]["reviewed_revision"] == 2


def test_database_search_unicode_filters_and_pagination(repository, monkeypatch):
    batch_id, job_id = uuid4(), uuid4()
    created = datetime(2026, 1, 1, tzinfo=UTC)
    ids = [uuid4() for _ in range(205)]
    with session_scope(repository.factory) as session:
        session.add(models.Batch(id=batch_id))
        session.flush()
        session.add(models.ProcessingJob(id=job_id, batch_id=batch_id))
        session.add_all([models.Document(id=document_id, batch_id=batch_id,
            original_filename=f"document-{index:03}.pdf", file_type="pdf",
            file_size_bytes=1, status="completed" if index < 103 else "failed",
            validation_status="valid" if index < 103 else "not_validated",
            search_terms=[f"document-{index:03}.pdf", "straße σίσυφος 100%_".casefold()],
            created_at=created) for index, document_id in enumerate(ids)])
        session.flush()
        session.add_all([models.JobDocument(job_id=job_id, document_id=document_id, position=index)
                         for index, document_id in enumerate(ids)])
    monkeypatch.setattr(repository, "search_snapshot", lambda: pytest.fail("Search must execute in SQL"))
    def search(**kwargs):
        defaults = dict(q=None, file_type=None, status=None, validation_status=None,
                        batch_id=None, limit=20, offset=0, max_limit=100)
        return search_documents(repository, **(defaults | kwargs))
    first = search(q=" STRASSE ")
    second = search(q="strasse", offset=20)
    assert first.total == second.total == 205
    assert [item.document_id for item in first.documents] == sorted(ids, key=str)[:20]
    assert [item.document_id for item in second.documents] == sorted(ids, key=str)[20:40]
    assert search(q="ΣΊΣΥΦΟΣ").total == 205
    assert search(q="100%_").total == 205
    assert search(q="100X").total == 0
    assert search(file_type=".PDF", status=JobStatus.COMPLETED, batch_id=batch_id).total == 103
    from app.validation.models import ValidationStatus
    assert search(status=JobStatus.FAILED, validation_status=ValidationStatus.NOT_VALIDATED).total == 102
    assert len(search(batch_id=batch_id, offset=200, limit=20).documents) == 5


def test_database_search_replaces_corrected_terms_and_keeps_source(repository):
    record, job = make_document(repository)
    processed = DocumentResult(document_id=str(record.document_id), filename=record.original_filename,
        file_type="pdf", status=ProcessingStatus.SUCCESS, metadata=DocumentMetadata(file_size_bytes=6),
        pages=[PageResult(page_number=1, status=ProcessingStatus.SUCCESS, text="Original source Straße")])
    repository.store_processed(record.document_id, processed)
    repository.update_batch([duplicate_result(record, "Supplier", "OLD-IDENTITY")], job)
    record = repository.get_document(record.document_id)
    correct_document(repository, record.document_id, CorrectionRequest(revision=record.result_revision,
        invoice_index=0, fields={"invoice_number": "NEW-IDENTITY"}, reason="Checked"))
    def total(keyword):
        return search_documents(repository, q=keyword, file_type=None, status=None,
            validation_status=None, batch_id=None, limit=20, offset=0, max_limit=100).total
    assert total("OLD-IDENTITY") == 0
    assert total("new-identity") == 1
    assert total("STRASSE") == 1


def test_search_projection_migration_backfills_existing_documents(repository, monkeypatch):
    from alembic import command
    from alembic.config import Config
    record, job = make_document(repository)
    processed = DocumentResult(document_id=str(record.document_id), filename=record.original_filename,
        file_type="pdf", status=ProcessingStatus.SUCCESS, metadata=DocumentMetadata(file_size_bytes=6),
        pages=[PageResult(page_number=1, status=ProcessingStatus.SUCCESS, text="Legacy Straße")])
    repository.store_processed(record.document_id, processed)
    repository.update_batch([duplicate_result(record, "Company", "BACKFILL-001")], job)
    monkeypatch.setenv("DATABASE_URL", os.environ["TEST_DATABASE_URL"])
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.downgrade(config, "3f7d4a9c0123")
    try:
        command.upgrade(config, "head")
    except BaseException:
        # Restore the schema for the fixture and any following tests.
        command.upgrade(config, "head")
        raise
    total, documents = repository.search_page(keyword="strasse", file_type=None, status=None,
        validation_status=None, batch_id=record.batch_id, limit=20, offset=0)
    assert total == 1 and documents[0].document_id == record.document_id
    total, _ = repository.search_page(keyword="backfill-001", file_type=None, status=None,
        validation_status=None, batch_id=record.batch_id, limit=20, offset=0)
    assert total == 1


def test_semantic_ranking_pagination_and_stale_exclusion(repository):
    vector_a = [1.0, 0.0] + [0.0] * 766
    vector_b = [0.0, 1.0] + [0.0] * 766
    first, first_job = make_document(repository)
    second, second_job = make_document(repository)
    for record, job, number in ((first, first_job, "A"), (second, second_job, "B")):
        processed = DocumentResult(document_id=str(record.document_id), filename=record.original_filename,
            file_type="pdf", status=ProcessingStatus.SUCCESS, metadata=DocumentMetadata(file_size_bytes=6),
            pages=[PageResult(page_number=1, status=ProcessingStatus.SUCCESS, text=f"Source {number}")])
        repository.store_processed(record.document_id, processed)
        repository.update_batch([duplicate_result(record, "Supplier", number)], job)
    index_document(repository, first.document_id, embed=lambda _: vector_a)
    index_document(repository, second.document_id, embed=lambda _: vector_b)
    def query(offset=0, **filters):
        return repository.semantic_search_page(vector=vector_a, file_type=filters.get("file_type"),
            status=filters.get("status"), validation_status=None, batch_id=filters.get("batch_id"),
            limit=1, offset=offset)
    total, page = query()
    assert total == 2 and page[0].document_id == first.document_id
    assert query(1)[1][0].document_id == second.document_id
    assert query(batch_id=second.batch_id)[1][0].document_id == second.document_id
    assert query(file_type="xlsx")[0] == 0
    assert query(status=JobStatus.COMPLETED)[0] == 2
    with session_scope(repository.factory) as session:
        chunks = session.scalars(select(models.SearchChunk).join(models.ProcessingAttempt).where(models.ProcessingAttempt.document_id == first.document_id)).all()
        for chunk in chunks:
            chunk.embedding_model = "incompatible-model"
    assert query()[0] == 1
    index_document(repository, first.document_id, embed=lambda _: vector_a)
    first = repository.get_document(first.document_id)
    correct_document(repository, first.document_id, CorrectionRequest(revision=first.result_revision,
        invoice_index=0, fields={"invoice_number": "NEW"}, reason="Checked"))
    assert query()[0] == 1 and query()[1][0].document_id == second.document_id
    index_document(repository, first.document_id, embed=lambda _: vector_a)
    assert query()[0] == 2 and query()[1][0].document_id == first.document_id


def test_search_deduplicates_identical_files_before_pagination(repository):
    first, first_job = make_document(repository)
    duplicate, duplicate_job = make_document(repository)
    duplicate.original_filename = "renamed.pdf"
    repository.update_document(duplicate)
    different = DocumentRecord(batch_id=uuid4(), original_filename="invoice.pdf",
        file_type="pdf", file_size_bytes=6)
    repository.create_document(different)
    repository.store_file(different.document_id, b"%PDF-y")
    different_job = ProcessingJob(batch_id=different.batch_id, document_ids=[different.document_id])
    repository.create_job(different_job)
    different = repository.get_document(different.document_id)
    different.status = JobStatus.PROCESSING
    different.processing_attempt = 1
    repository.update_document(different)
    for record, job in ((first, first_job), (duplicate, duplicate_job), (different, different_job)):
        processed = DocumentResult(document_id=str(record.document_id), filename=record.original_filename,
            file_type="pdf", status=ProcessingStatus.SUCCESS, metadata=DocumentMetadata(file_size_bytes=6),
            pages=[PageResult(page_number=1, status=ProcessingStatus.SUCCESS, text="shared term")])
        repository.store_processed(record.document_id, processed)
        repository.update_batch([duplicate_result(record, "Supplier", str(record.document_id))], job)
        index_document(repository, record.document_id, embed=lambda _: [1.0] + [0.0] * 767)
    # Exercise the legacy-file backfill as well as new upload hashes.
    with session_scope(repository.factory) as session:
        session.get(models.Document, first.document_id).content_hash = None
    filters = dict(file_type=None, status=None, validation_status=None, batch_id=None, limit=1)
    for semantic in (False, True):
        def search(offset, deduplicate=True):
            if semantic:
                return repository.semantic_search_page(vector=[1.0] + [0.0] * 767,
                    offset=offset, deduplicate=deduplicate, **filters)
            return repository.search_page(keyword="shared term", offset=offset,
                deduplicate=deduplicate, **filters)
        assert search(0, False)[0] == 3
        total, page1 = search(0)
        _, page2 = search(1)
        assert total == 2
        assert {page1[0].document_id, page2[0].document_id} == {first.document_id, different.document_id}
        assert search(2)[1] == []
        assert search(0, False)[0] == 3


def test_failed_index_can_be_retried_without_affecting_keyword_search(repository, monkeypatch):
    import app.services.search_indexing as indexing
    record, job = make_document(repository)
    processed = DocumentResult(document_id=str(record.document_id), filename=record.original_filename,
        file_type="pdf", status=ProcessingStatus.SUCCESS, metadata=DocumentMetadata(file_size_bytes=6),
        pages=[PageResult(page_number=1, status=ProcessingStatus.SUCCESS, text="Retryable document")])
    repository.store_processed(record.document_id, processed)
    repository.update_batch([duplicate_result(record, "Example", "RETRY-INDEX")], job)
    def fail(_):
        raise RuntimeError("provider unavailable")
    monkeypatch.setattr(indexing, "embed_text", fail)
    indexing.index_pending(repository)
    assert search_documents(repository, q="RETRY-INDEX", file_type=None, status=None,
        validation_status=None, batch_id=record.batch_id, limit=20, offset=0, max_limit=100).total == 1
    monkeypatch.setattr(indexing, "embed_text", lambda _: [1.0] + [0.0] * 767)
    indexing.index_pending(repository)
    total, documents = repository.semantic_search_page(vector=[1.0] + [0.0] * 767,
        file_type=None, status=None, validation_status=None, batch_id=record.batch_id, limit=20, offset=0)
    assert total == 1 and documents[0].document_id == record.document_id


def test_automatic_indexing_after_upload_and_correction(tmp_path, monkeypatch):
    from threading import Lock
    import app.services.search_indexing as indexing
    from app.services.processing_service import process_job
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not configured")
    if not (make_url(url).database or "").startswith("docintel_test_"):
        pytest.fail("A separately created docintel_test_* database is required")
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(tmp_path))
    monkeypatch.setenv("SEMANTIC_INDEXING_ENABLED", "true")
    target = []
    release = Event()
    indexed = Event()
    counter = []
    counter_lock = Lock()
    original = indexing.index_document
    def run(repo, job_id):
        assert release.wait(15)
        process_job(repo, job_id)
    def index(repo, document_id):
        value = original(repo, document_id)
        if target and str(document_id) == target[0]:
            with counter_lock:
                counter.append(value)
            indexed.set()
        return value
    monkeypatch.setattr("app.services.job_queue.process_job", run)
    monkeypatch.setattr(indexing, "index_document", index)
    monkeypatch.setattr(indexing, "embed_text", lambda _: [1.0] + [0.0] * 767)
    monkeypatch.setattr("app.services.processing_service.initialize_gemini_client", lambda **kwargs: object())
    monkeypatch.setattr("app.services.processing_service.process_document", lambda filename, content, document_id: DocumentResult(document_id=document_id, filename=filename, file_type="pdf", status=ProcessingStatus.SUCCESS, metadata=DocumentMetadata(file_size_bytes=len(content)), pages=[PageResult(page_number=1, status=ProcessingStatus.SUCCESS, text="Source invoice")]))
    monkeypatch.setattr("app.services.processing_service.extract_document", lambda result, client, **kwargs: InvoiceExtractionResult(document_id=result.document_id, filename=result.filename, file_type="pdf", status=ProcessingStatus.SUCCESS, invoices=[InvoiceData(invoice_number="AUTO", supplier_name="Example")]))
    with TestClient(create_app()) as client:
        upload = client.post("/api/documents/upload", files={"files": ("auto.pdf", b"%PDF-test")})
        assert upload.status_code == 202
        target.append(upload.json()["documents"][0]["document_id"])
        release.set()
        assert indexed.wait(20)
        indexed.clear()
        doc = client.get(f"/api/documents/{target[0]}/results").json()
        response = client.patch(f"/api/documents/{target[0]}/corrections", json={"revision": doc["revision"], "invoice_index": 0, "fields": {"invoice_number": "UPDATED"}, "reason": "Checked"})
        assert response.status_code == 200
        assert indexed.wait(20)
        with counter_lock:
            assert len(counter) >= 2
        with session_scope(client.app.state.repository.factory) as session:
            chunks = session.scalars(select(models.SearchChunk).join(models.ProcessingAttempt).where(models.ProcessingAttempt.document_id == UUID(target[0]))).all()
            assert any("UPDATED" in chunk.content for chunk in chunks)
            assert all(chunk.embedding_version == f"revision:{response.json()['revision']}" for chunk in chunks)


def test_semantic_query_embedding_failure_is_sanitized(repository, monkeypatch):
    from app.api.errors import OperationError
    from app.services.search_embeddings import EmbeddingUnavailable
    monkeypatch.setattr("app.services.search_embeddings.embed_text", lambda *a, **k: (_ for _ in ()).throw(EmbeddingUnavailable("private")))
    with pytest.raises(OperationError) as error:
        search_documents(repository, q="meaning", file_type=None, status=None,
            validation_status=None, batch_id=None, limit=20, offset=0, max_limit=100, mode="semantic")
    assert error.value.status_code == 503
    assert "private" not in error.value.safe_message


def test_http_semantic_search_and_error_envelope(tmp_path, monkeypatch):
    from app.services.search_embeddings import EmbeddingUnavailable
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not configured")
    if not (make_url(url).database or "").startswith("docintel_test_"):
        pytest.fail("A separately created docintel_test_* database is required")
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(tmp_path))
    vector = [1.0] + [0.0] * 767
    monkeypatch.setattr("app.services.search_embeddings.embed_text", lambda *a, **k: vector)
    with TestClient(create_app()) as client:
        repository = client.app.state.repository
        record, job = make_document(repository)
        processed = DocumentResult(document_id=str(record.document_id), filename=record.original_filename,
            file_type="pdf", status=ProcessingStatus.SUCCESS, metadata=DocumentMetadata(file_size_bytes=6),
            pages=[PageResult(page_number=1, status=ProcessingStatus.SUCCESS, text="Semantic result")])
        repository.store_processed(record.document_id, processed)
        repository.update_batch([duplicate_result(record, "Example", "HTTP-SEMANTIC")], job)
        index_document(repository, record.document_id, embed=lambda _: vector)
        response = client.get("/api/documents/search", params={"mode": "semantic", "q": "meaning", "batch_id": str(record.batch_id)})
        assert response.status_code == 200
        assert response.json()["total"] == 1
        assert response.json()["documents"][0]["document_id"] == str(record.document_id)
        assert client.get("/api/documents/search", params={"mode": "semantic"}).status_code == 422
        assert client.get("/api/documents/search", params={"mode": "invalid"}).status_code == 422
        def fail(*args, **kwargs):
            raise EmbeddingUnavailable("secret")
        monkeypatch.setattr("app.services.search_embeddings.embed_text", fail)
        error = client.get("/api/documents/search", params={"mode": "semantic", "q": "meaning"})
        assert error.status_code == 503 and "secret" not in error.text


def test_automatic_indexing_after_reprocessing(tmp_path, monkeypatch):
    import app.services.search_indexing as indexing
    from app.services.processing_service import process_job
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not configured")
    if not (make_url(url).database or "").startswith("docintel_test_"):
        pytest.fail("A separately created docintel_test_* database is required")
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(tmp_path))
    monkeypatch.setenv("SEMANTIC_INDEXING_ENABLED", "true")
    release, indexed = Event(), Event()
    target = []
    attempts = []
    original = indexing.index_document
    def run(repo, job_id):
        assert release.wait(15)
        process_job(repo, job_id)
    def index(repo, document_id):
        result = original(repo, document_id)
        if target and str(document_id) == target[0]:
            indexed.set()
        return result
    def extract(result, client, **kwargs):
        attempts.append(1)
        return InvoiceExtractionResult(document_id=result.document_id, filename=result.filename,
            file_type="pdf", status=ProcessingStatus.PARTIAL_SUCCESS if len(attempts) == 1 else ProcessingStatus.SUCCESS,
            invoices=[InvoiceData(invoice_number=f"ATTEMPT-{len(attempts)}", supplier_name="Example")])
    monkeypatch.setattr("app.services.job_queue.process_job", run)
    monkeypatch.setattr(indexing, "index_document", index)
    monkeypatch.setattr(indexing, "embed_text", lambda _: [1.0] + [0.0] * 767)
    monkeypatch.setattr("app.services.processing_service.initialize_gemini_client", lambda **kwargs: object())
    monkeypatch.setattr("app.services.processing_service.process_document", lambda filename, content, document_id: DocumentResult(document_id=document_id, filename=filename, file_type="pdf", status=ProcessingStatus.SUCCESS, metadata=DocumentMetadata(file_size_bytes=len(content)), pages=[PageResult(page_number=1, status=ProcessingStatus.SUCCESS, text="Invoice text")]))
    monkeypatch.setattr("app.services.processing_service.extract_document", extract)
    with TestClient(create_app()) as client:
        upload = client.post("/api/documents/upload", files={"files": ("retry.pdf", b"%PDF-test")})
        assert upload.status_code == 202
        target.append(upload.json()["documents"][0]["document_id"])
        release.set()
        assert indexed.wait(20)
        indexed.clear()
        assert client.post(f"/api/documents/{target[0]}/reprocess").status_code == 202
        assert indexed.wait(20)
        with session_scope(client.app.state.repository.factory) as session:
            current = session.get(models.Document, UUID(target[0]))
            chunks = session.scalars(select(models.SearchChunk).join(models.ProcessingAttempt).where(
                models.ProcessingAttempt.document_id == current.id,
                models.ProcessingAttempt.attempt_number == 2)).all()
            assert any("ATTEMPT-2" in chunk.content for chunk in chunks)
            assert all(chunk.embedding_version == f"revision:{current.result_revision}" for chunk in chunks)
