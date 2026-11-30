"""Correction and explicit reprocessing API regression tests."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Event
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.ai_extraction.models import ExtractionIssue, InvoiceData, InvoiceExtractionResult, InvoiceLineItem
from app.config import APIConfig
from app.document_processing.models import DocumentMetadata, DocumentResult, ProcessingStatus
from app.main import create_app
from app.storage.models import DocumentRecord, JobStatus
from app.validation.pipeline import validate_documents


def seed(repo, batch, name="invoice.pdf", status=JobStatus.COMPLETED):
    record = DocumentRecord(batch_id=batch, original_filename=name, file_type="pdf",
                            file_size_bytes=6, status=status, result_revision=1,
                            processing_attempt=1)
    invoice = InvoiceData(invoice_number="001", supplier_name="Example", currency="USD",
                          subtotal=Decimal("100"), tax=Decimal("10"), total=Decimal("130"),
                          line_items=[InvoiceLineItem(description="Product", quantity=Decimal("2"),
                                                      unit_price=Decimal("50"), amount=Decimal("100"))],
                          issues=[ExtractionIssue(field_name="total", issue_type="ambiguous", message="unclear")])
    extraction = InvoiceExtractionResult(document_id=str(record.document_id), filename=name,
                                         file_type="pdf", status=ProcessingStatus.SUCCESS,
                                         invoices=[invoice])
    record.original_extraction = extraction.model_copy(deep=True)
    record.current_extraction = extraction.model_copy(deep=True)
    record.validation_result = validate_documents([extraction]).documents[0]
    record.validation_status = record.validation_result.status
    repo.create_document(record)
    repo.store_file(record.document_id, b"%PDF-x")
    return record


def test_correction_revalidates_batch_and_preserves_original(tmp_path):
    app = create_app(APIConfig(temporary_storage_directory=tmp_path))
    with TestClient(app) as client:
        batch = uuid4()
        first = seed(app.state.repository, batch, "first.pdf")
        second = seed(app.state.repository, batch, "second.xlsx")
        payload = {"revision": 1, "invoice_index": 0, "fields": {"total": "110.00"},
                   "reason": "Checked against invoice"}
        response = client.patch(f"/api/documents/{first.document_id}/corrections", json=payload)
        assert response.status_code == 200
        assert response.json()["revision"] == 2
        assert set(response.json()["affected_document_ids"]) == {str(first.document_id), str(second.document_id)}
        result = client.get(f"/api/documents/{first.document_id}/results").json()
        assert result["original_extraction"]["invoices"][0]["total"] == "130"
        assert result["extraction"]["invoices"][0]["total"] == "110.00"
        assert result["extraction"]["invoices"][0]["issues"] == []
        assert result["corrections"][0]["changes"]["total"]["new"] == "110.00"
        assert app.state.repository.get_document(second.document_id).result_revision == 2
        assert client.patch(f"/api/documents/{first.document_id}/corrections", json=payload).status_code == 409


@pytest.mark.parametrize("body", [
    {"revision": 1, "invoice_index": 1, "fields": {"total": "1"}, "reason": "x"},
    {"revision": 1, "invoice_index": 0, "fields": {"total": "NaN"}, "reason": "x"},
    {"revision": 1, "invoice_index": 0, "fields": {"other": "x"}, "reason": "x"},
    {"revision": 1, "invoice_index": 0, "fields": {}, "reason": "x"},
    {"revision": 1, "invoice_index": 0, "fields": {"total": "130"}, "reason": "x"},
    {"revision": 1, "invoice_index": 0, "fields": {"total": "2"}, "reason": " "},
    {"revision": 1, "invoice_index": 0, "line_item_updates": [{"line_item_index": 2, "fields": {"amount": "1"}}], "reason": "x"},
    {"revision": 1, "invoice_index": 0, "line_item_updates": [{"line_item_index": 0, "fields": {"amount": "1"}}, {"line_item_index": 0, "fields": {"amount": "2"}}], "reason": "x"},
])
def test_invalid_corrections_do_not_change_results(tmp_path, body):
    app = create_app(APIConfig(temporary_storage_directory=tmp_path))
    with TestClient(app) as client:
        record = seed(app.state.repository, uuid4())
        assert client.patch(f"/api/documents/{record.document_id}/corrections", json=body).status_code == 422
        assert app.state.repository.get_document(record.document_id).result_revision == 1


def test_correction_search_null_and_multiple_updates(tmp_path):
    app = create_app(APIConfig(temporary_storage_directory=tmp_path))
    with TestClient(app) as client:
        record = seed(app.state.repository, uuid4())
        response = client.patch(f"/api/documents/{record.document_id}/corrections", json={
            "revision": 1, "invoice_index": 0,
            "fields": {"invoice_number": "NEW-009", "supplier_name": None},
            "line_item_updates": [{"line_item_index": 0, "fields": {"description": "New widget", "quantity": "3"}}],
            "reason": "Verified",
        })
        assert response.status_code == 200
        result = client.get(f"/api/documents/{record.document_id}/results").json()
        invoice = result["extraction"]["invoices"][0]
        assert invoice["supplier_name"] is None and invoice["line_items"][0]["quantity"] == "3"
        assert client.get("/api/documents/search", params={"q": "NEW-009"}).json()["total"] == 1
        assert client.get("/api/documents/search", params={"q": "New widget"}).json()["total"] == 1
        assert client.get("/api/documents/search", params={"q": "001"}).json()["total"] == 0


def test_concurrent_corrections_cannot_both_commit(tmp_path):
    app = create_app(APIConfig(temporary_storage_directory=tmp_path))
    with TestClient(app) as client:
        record = seed(app.state.repository, uuid4())
        def update(value):
            return client.patch(f"/api/documents/{record.document_id}/corrections", json={
                "revision": 1, "invoice_index": 0, "fields": {"total": str(value)}, "reason": "review"}).status_code
        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(update, [110, 120]))
        assert sorted(statuses) == [200, 409]
        assert app.state.repository.get_document(record.document_id).result_revision == 2


def test_reprocess_actual_queue_preserves_attempt_history(tmp_path, monkeypatch):
    done = Event()
    from app.services.processing_service import process_job
    def run(repo, job_id):
        try:
            process_job(repo, job_id)
        finally:
            done.set()
    monkeypatch.setattr("app.services.job_queue.process_job", run)
    monkeypatch.setattr("app.services.processing_service.initialize_gemini_client", lambda **kwargs: object())
    def process(filename, content, document_id):
        return DocumentResult(document_id=document_id, filename=filename, file_type="pdf",
                              status=ProcessingStatus.SUCCESS,
                              metadata=DocumentMetadata(file_size_bytes=len(content)))
    def extract(result, client, **kwargs):
        return InvoiceExtractionResult(document_id=result.document_id, filename=result.filename,
            file_type="pdf", status=ProcessingStatus.SUCCESS,
            invoices=[InvoiceData(invoice_number="NEW", supplier_name="Example")])
    monkeypatch.setattr("app.services.processing_service.process_document", process)
    monkeypatch.setattr("app.services.processing_service.extract_document", extract)
    app = create_app(APIConfig(temporary_storage_directory=tmp_path))
    with TestClient(app) as client:
        record = seed(app.state.repository, uuid4(), status=JobStatus.FAILED)
        response = client.post(f"/api/documents/{record.document_id}/reprocess")
        assert response.status_code == 202 and response.json()["attempt"] == 2
        assert done.wait(10)
        final = app.state.repository.get_document(record.document_id)
        assert final.status == JobStatus.COMPLETED and final.processing_attempt == 2
        assert final.result_revision == 2 and len(final.attempt_history) == 1
        assert final.attempt_history[0]["current_extraction"]["invoices"][0]["invoice_number"] == "001"
        assert final.current_extraction.invoices[0].invoice_number == "NEW"
        assert client.get(f"/api/documents/{record.document_id}/results").status_code == 200


def test_correction_validation_failure_does_not_publish(tmp_path, monkeypatch):
    app = create_app(APIConfig(temporary_storage_directory=tmp_path))
    with TestClient(app, raise_server_exceptions=False) as client:
        record = seed(app.state.repository, uuid4())
        before = app.state.repository.get_document(record.document_id)
        def fail(*args, **kwargs):
            raise RuntimeError("sensitive details")
        monkeypatch.setattr("app.services.correction_service.validate_documents", fail)
        response = client.patch(f"/api/documents/{record.document_id}/corrections", json={
            "revision": 1, "invoice_index": 0, "fields": {"total": "110"}, "reason": "review"})
        assert response.status_code == 500 and "sensitive" not in response.text
        assert app.state.repository.get_document(record.document_id) == before


def test_reprocess_scheduling_failure_restores_snapshot(tmp_path, monkeypatch):
    app = create_app(APIConfig(temporary_storage_directory=tmp_path))
    with TestClient(app) as client:
        record = seed(app.state.repository, uuid4(), status=JobStatus.FAILED)
        before = app.state.repository.get_document(record.document_id)
        def fail(job_id):
            raise RuntimeError("unavailable")
        monkeypatch.setattr(app.state.job_queue, "schedule", fail)
        response = client.post(f"/api/documents/{record.document_id}/reprocess")
        assert response.status_code == 503
        after = app.state.repository.get_document(record.document_id)
        assert after == before
        assert app.state.repository.begin_batch_operation(record.batch_id)
        app.state.repository.end_batch_operation(record.batch_id)


@pytest.mark.parametrize("status", [JobStatus.COMPLETED, JobStatus.QUEUED, JobStatus.PROCESSING])
def test_reprocess_rejects_ineligible_lifecycle(tmp_path, status):
    app = create_app(APIConfig(temporary_storage_directory=tmp_path))
    with TestClient(app) as client:
        record = seed(app.state.repository, uuid4(), status=status)
        assert client.post(f"/api/documents/{record.document_id}/reprocess").status_code == 409


def test_reprocess_rejects_corrected_partial_and_missing_original(tmp_path):
    from app.storage.models import CorrectionRecord

    app = create_app(APIConfig(temporary_storage_directory=tmp_path))
    with TestClient(app) as client:
        record = seed(app.state.repository, uuid4(), status=JobStatus.PARTIAL_SUCCESS)
        record = app.state.repository.get_document(record.document_id)
        record.correction_history.append(CorrectionRecord(revision=1))
        app.state.repository.update_document(record)
        assert client.post(f"/api/documents/{record.document_id}/reprocess").status_code == 409
        failed = seed(app.state.repository, uuid4(), status=JobStatus.FAILED)
        (app.state.repository.directory / str(failed.document_id)).unlink()
        assert client.post(f"/api/documents/{failed.document_id}/reprocess").status_code == 409


def test_multiple_invoices_line_item_updates_and_repeated_history(tmp_path):
    app = create_app(APIConfig(temporary_storage_directory=tmp_path))
    with TestClient(app) as client:
        record = seed(app.state.repository, uuid4())
        record = app.state.repository.get_document(record.document_id)
        record.current_extraction.invoices.append(record.current_extraction.invoices[0].model_copy(deep=True))
        record.current_extraction.invoices[1].invoice_number = "second"
        app.state.repository.update_document(record)
        response = client.patch(f"/api/documents/{record.document_id}/corrections", json={
            "revision": 1, "invoice_index": 1, "fields": {"total": "110.00"},
            "line_item_updates": [{"line_item_index": 0, "fields": {"amount": "99.99", "description": "Changed"}}],
            "reason": "checked",
        })
        assert response.status_code == 200
        response = client.patch(f"/api/documents/{record.document_id}/corrections", json={
            "revision": 2, "invoice_index": 1, "fields": {"customer_name": "Updated customer"}, "reason": "checked again",
        })
        assert response.status_code == 200 and response.json()["revision"] == 3
        result = client.get(f"/api/documents/{record.document_id}/results").json()
        assert len(result["corrections"]) == 2
        assert result["extraction"]["invoices"][0]["invoice_number"] == "001"
        assert result["extraction"]["invoices"][1]["line_items"][0]["amount"] == "99.99"


@pytest.mark.parametrize(("field", "value"), [
    ("invoice_number", "000123"), ("invoice_date", "2026-01-15"),
    ("supplier_name", "New supplier"), ("customer_name", "New customer"),
    ("subtotal", "100.001"), ("tax", "10.001"),
    ("total", "110.001"), ("currency", "EUR"),
])
def test_supported_invoice_corrections(tmp_path, field, value):
    app = create_app(APIConfig(temporary_storage_directory=tmp_path))
    with TestClient(app) as client:
        record = seed(app.state.repository, uuid4())
        response = client.patch(f"/api/documents/{record.document_id}/corrections", json={
            "revision": 1, "invoice_index": 0, "fields": {field: value}, "reason": "verified"})
        assert response.status_code == 200
        result = client.get(f"/api/documents/{record.document_id}/results").json()
        assert result["extraction"]["invoices"][0][field] == value


@pytest.mark.parametrize(("field", "value"), [
    ("description", "Revised"), ("quantity", "3.125"),
    ("unit_price", "50.125"), ("amount", "150.375"),
])
def test_supported_line_item_corrections(tmp_path, field, value):
    app = create_app(APIConfig(temporary_storage_directory=tmp_path))
    with TestClient(app) as client:
        record = seed(app.state.repository, uuid4())
        response = client.patch(f"/api/documents/{record.document_id}/corrections", json={
            "revision": 1, "invoice_index": 0,
            "line_item_updates": [{"line_item_index": 0, "fields": {field: value}}],
            "reason": "verified"})
        assert response.status_code == 200
        result = client.get(f"/api/documents/{record.document_id}/results").json()
        assert result["extraction"]["invoices"][0]["line_items"][0][field] == value


def test_reprocessing_revalidates_corrected_sibling_without_reextracting(tmp_path, monkeypatch):
    from app.services.processing_service import process_job

    done = Event()
    def run(repo, job_id):
        try:
            process_job(repo, job_id)
        finally:
            done.set()
    monkeypatch.setattr("app.services.job_queue.process_job", run)
    monkeypatch.setattr("app.services.processing_service.initialize_gemini_client", lambda **kwargs: object())
    calls = []
    def process(filename, content, document_id):
        calls.append(document_id)
        return DocumentResult(document_id=document_id, filename=filename, file_type="pdf",
                              status=ProcessingStatus.SUCCESS,
                              metadata=DocumentMetadata(file_size_bytes=len(content)))
    def extract(result, client, **kwargs):
        return InvoiceExtractionResult(document_id=result.document_id, filename=result.filename,
            file_type="pdf", status=ProcessingStatus.SUCCESS,
            invoices=[InvoiceData(invoice_number="NEW", supplier_name="Example")])
    monkeypatch.setattr("app.services.processing_service.process_document", process)
    monkeypatch.setattr("app.services.processing_service.extract_document", extract)
    app = create_app(APIConfig(temporary_storage_directory=tmp_path))
    with TestClient(app) as client:
        batch = uuid4()
        sibling = seed(app.state.repository, batch, "sibling.pdf")
        failed = seed(app.state.repository, batch, "failed.pdf", JobStatus.FAILED)
        correction = client.patch(f"/api/documents/{sibling.document_id}/corrections", json={
            "revision": 1, "invoice_index": 0, "fields": {"total": "110"}, "reason": "verified"})
        assert correction.status_code == 200
        before = app.state.repository.get_document(sibling.document_id)
        response = client.post(f"/api/documents/{failed.document_id}/reprocess")
        assert response.status_code == 202 and done.wait(10)
        after = app.state.repository.get_document(sibling.document_id)
        assert calls == [str(failed.document_id)]
        assert after.current_extraction.invoices[0].total == Decimal("110")
        assert after.correction_history == before.correction_history
        assert after.result_revision >= before.result_revision
        assert app.state.repository.get_document(failed.document_id).status == JobStatus.COMPLETED


def test_failed_reprocessing_can_be_retried_without_presenting_old_results(tmp_path, monkeypatch):
    from app.services.processing_service import process_job

    done = Event()
    def run(repo, job_id):
        try:
            process_job(repo, job_id)
        finally:
            done.set()
    monkeypatch.setattr("app.services.job_queue.process_job", run)
    def fail(*args, **kwargs):
        raise RuntimeError("processing failed")
    monkeypatch.setattr("app.services.processing_service.process_document", fail)
    app = create_app(APIConfig(temporary_storage_directory=tmp_path))
    with TestClient(app) as client:
        record = seed(app.state.repository, uuid4(), status=JobStatus.FAILED)
        for attempt in (2, 3):
            done.clear()
            response = client.post(f"/api/documents/{record.document_id}/reprocess")
            assert response.status_code == 202 and response.json()["attempt"] == attempt
            assert done.wait(10)
            # Wait for the worker to release its batch reservation.
            client.portal.call(app.state.job_queue.queue.join)
            stored = app.state.repository.get_document(record.document_id)
            assert stored.status == JobStatus.FAILED
            assert stored.current_extraction.invoices == []
            assert stored.result_revision == attempt
            assert client.get(f"/api/documents/{record.document_id}/results").status_code == 409
        assert len(stored.attempt_history) == 2
