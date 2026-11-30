"""Status, result and keyword search API tests."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from decimal import Decimal
from threading import Event
import json
from unittest.mock import Mock
from uuid import UUID, uuid4

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.ai_extraction.models import InvoiceData, InvoiceExtractionResult, InvoiceLineItem
from app.ai_extraction.models import ExtractionMetrics, SourceReference
from app.ai_extraction.gemini_client import GeminiResponse
from app.ai_extraction.pipeline import extract_document as real_extract_document
from app.config import APIConfig
from app.document_processing.models import (
    DocumentMetadata, DocumentResult, PageResult, ProcessingError, ProcessingStatus,
)
from app.document_processing.tabular_models import TabularResult
from app.main import create_app
from app.storage.models import CorrectionRecord, DocumentRecord, JobStatus, ProcessingStage, SafeError
from app.validation.pipeline import validate_document


@pytest.fixture
def api(tmp_path):
    app = create_app(APIConfig(temporary_storage_directory=tmp_path))
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client, app.state.repository


def make_record(status=JobStatus.COMPLETED, name="report.pdf", batch=None):
    record = DocumentRecord(batch_id=batch or uuid4(), original_filename=name,
                            file_type="pdf", file_size_bytes=20, status=status)
    return record


def add_results(record, *, number="INV-001", supplier="Acme", customer="Buyer"):
    invoice = InvoiceData(invoice_number=number, supplier_name=supplier,
                          customer_name=customer, total=Decimal("10.25"),
                          line_items=[InvoiceLineItem(description="Blue Widget", amount=Decimal("10.25"))])
    extraction = InvoiceExtractionResult(
        document_id=str(record.document_id), filename=record.original_filename,
        file_type=record.file_type, status=ProcessingStatus.SUCCESS,
        invoices=[invoice], warnings=["Uncertain OCR"],
    )
    record.original_extraction = extraction.model_copy(deep=True)
    record.current_extraction = extraction.model_copy(deep=True)
    record.validation_result = validate_document(extraction)
    record.validation_status = record.validation_result.status
    record.result_revision = 1
    return record


@pytest.mark.parametrize("status", list(JobStatus))
def test_status_reports_lifecycle_without_results(api, status):
    client, repo = api
    record = make_record(status)
    record.current_stage = ProcessingStage.AI_EXTRACTION
    record.processing_attempt = 2
    record.error = SafeError(code="SAFE", message="C:/private/secret")
    repo.create_document(record)
    response = client.get(f"/api/documents/{record.document_id}/status")
    assert response.status_code == 200
    result = response.json()
    assert result["status"] == status.value
    assert result["stage"] == "ai_extraction" and result["attempt"] == 2
    assert result["validation_status"] is None and result["started_at"] is None
    assert result["created_at"].endswith("Z")
    assert "private" not in response.text
    assert "extraction" not in result and "stored_file_reference" not in result


def test_unknown_and_invalid_ids_have_sanitized_errors(api):
    client, _ = api
    for suffix in ("status", "results"):
        assert client.get(f"/api/documents/{uuid4()}/{suffix}").status_code == 404
        response = client.get(f"/api/documents/invalid/{suffix}")
        assert response.status_code == 422 and "error" in response.json()


@pytest.mark.parametrize("status", [JobStatus.QUEUED, JobStatus.PROCESSING, JobStatus.FAILED, JobStatus.PARTIAL_SUCCESS])
def test_results_unavailable_without_usable_extraction(api, status):
    client, repo = api
    record = make_record(status)
    repo.create_document(record)
    response = client.get(f"/api/documents/{record.document_id}/results")
    assert response.status_code == 409 and "error" in response.json()


@pytest.mark.parametrize("status", [JobStatus.COMPLETED, JobStatus.PARTIAL_SUCCESS])
def test_results_preserve_models_precision_and_revisions(api, status):
    client, repo = api
    record = add_results(make_record(status))
    record.current_extraction.invoices[0].invoice_number = "NEW-0001"
    record.current_extraction.invoices.append(InvoiceData(invoice_number="002"))
    record.current_extraction.errors.append(ProcessingError(
        error_code="OCR", stage="ocr", message="C:/private/token=secret"
    ))
    record.correction_history.append(CorrectionRecord(revision=1, changes={"invoice_number": "NEW-0001"}))
    repo.create_document(record)
    response = client.get(f"/api/documents/{record.document_id}/results")
    assert response.status_code == 200
    result = response.json()
    assert result["original_extraction"]["invoices"][0]["invoice_number"] == "INV-001"
    assert result["extraction"]["invoices"][0]["invoice_number"] == "NEW-0001"
    assert len(result["extraction"]["invoices"]) == 2
    assert result["extraction"]["invoices"][0]["total"] == "10.25"
    assert result["extraction"]["invoices"][0]["line_items"][0]["description"] == "Blue Widget"
    assert result["validation"]["status"] == "requires_review"
    assert result["revision"] == 1 and len(result["corrections"]) == 1
    assert result["extraction"]["warnings"] == ["Uncertain OCR"]
    assert "private" not in response.text and "token=secret" not in response.text


def test_partial_results_can_have_no_validation(api):
    client, repo = api
    record = add_results(make_record(JobStatus.PARTIAL_SUCCESS))
    record.validation_result = None
    record.validation_status = None
    repo.create_document(record)
    response = client.get(f"/api/documents/{record.document_id}/results")
    assert response.status_code == 200 and response.json()["validation"] is None


def test_empty_search_and_openapi(api):
    client, _ = api
    response = client.get("/api/documents/search")
    assert response.json() == {"total": 0, "limit": 20, "offset": 0, "documents": []}
    paths = client.get("/openapi.json").json()["paths"]
    assert {"/api/documents/search", "/api/documents/{document_id}/status",
            "/api/documents/{document_id}/results"} <= set(paths)


@pytest.mark.parametrize("query", ["report", "REPORT", " inv-001 ", "ACME", "buyer", "widget", "text needle", "cell needle"])
def test_keyword_searches_requested_fields(api, query):
    client, repo = api
    record = add_results(make_record())
    repo.create_document(record)
    result = DocumentResult(
        document_id=str(record.document_id), filename=record.original_filename,
        status=ProcessingStatus.SUCCESS, metadata=DocumentMetadata(file_size_bytes=20),
        pages=[PageResult(page_number=1, status=ProcessingStatus.SUCCESS, text="Text Needle")],
    )
    repo.store_processed(record.document_id, result)
    if query == "cell needle":
        table = TabularResult(document_id=str(record.document_id), filename="book.xlsx",
                              file_type="xlsx", status=ProcessingStatus.SUCCESS,
                              metadata=DocumentMetadata(file_size_bytes=20),
                              dataframes={"Sheet": pd.DataFrame([[None, 42, "Cell Needle"]])})
        repo.store_processed(record.document_id, table)
    response = client.get("/api/documents/search", params={"q": query})
    assert response.status_code == 200 and response.json()["total"] == 1


def test_search_current_not_original_extraction(api):
    client, repo = api
    record = add_results(make_record(), number="ORIGINAL")
    record.current_extraction.invoices[0].invoice_number = "CURRENT"
    repo.create_document(record)
    assert client.get("/api/documents/search", params={"q": "ORIGINAL"}).json()["total"] == 0
    assert client.get("/api/documents/search", params={"q": "CURRENT"}).json()["total"] == 1


def test_filters_pagination_sort_counts_and_blank_query(api):
    client, repo = api
    batch = uuid4()
    records = [add_results(make_record(JobStatus.COMPLETED, f"{index}.pdf", batch))
               for index in range(3)]
    for record in records:
        record.created_at = datetime(2026, 1, 1, tzinfo=UTC)
        repo.create_document(record)
    repo.create_document(make_record(JobStatus.FAILED, "failed.pdf"))
    response = client.get("/api/documents/search", params={
        "q": "  ", "file_type": ".PDF", "status": "completed",
        "validation_status": "requires_review", "batch_id": str(batch),
        "limit": 2, "offset": 1,
    })
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 3 and len(payload["documents"]) == 2
    assert [item["document_id"] for item in payload["documents"]] == sorted(
        str(item.document_id) for item in records
    )[1:]
    assert all(item["invoice_count"] == 1 for item in payload["documents"])
    assert payload["documents"][0]["validation_issue_count"] == records[0].validation_result.issue_count
    assert client.get("/api/documents/search", params={"offset": 500}).json()["total"] == 4
    assert client.get("/api/documents/search", params={"offset": 500}).json()["documents"] == []
    assert client.get("/api/documents/search", params={"q": "not found"}).json()["total"] == 0


@pytest.mark.parametrize("params", [
    {"status": "nope"}, {"validation_status": "nope"}, {"file_type": "exe"},
    {"batch_id": "bad"}, {"limit": 0}, {"limit": 101}, {"offset": -1},
])
def test_invalid_search_parameters(api, params):
    client, _ = api
    assert client.get("/api/documents/search", params=params).status_code == 422


def test_status_and_search_concurrent_updates(api):
    client, repo = api
    record = make_record(JobStatus.QUEUED)
    repo.create_document(record)

    def update(index):
        item = repo.get_document(record.document_id)
        item.processing_attempt = index
        repo.update_document(item)
        status = client.get(f"/api/documents/{record.document_id}/status")
        search = client.get("/api/documents/search")
        return status.status_code, search.json()["total"]

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert all(result == (200, 1) for result in pool.map(update, range(30)))


def test_results_source_references_and_cross_document_issues(api):
    from app.validation.models import ValidationIssue, ValidationIssueCode

    client, repo = api
    record = add_results(make_record())
    record.current_extraction.invoices[0].sources = [SourceReference(page_numbers=[2])]
    record.validation_result.invoices[0].issues.append(ValidationIssue(
        code=ValidationIssueCode.CROSS_DOCUMENT_MISMATCH, field="total",
        message="Different from other.pdf (document ID: abc).", expected_value="20",
        actual_value="10", difference=Decimal("10"),
        sources=[SourceReference(page_numbers=[2])],
    ))
    repo.create_document(record)
    result = client.get(f"/api/documents/{record.document_id}/results").json()
    assert result["extraction"]["invoices"][0]["sources"][0]["page_numbers"] == [2]
    issue = result["validation"]["invoices"][0]["issues"][-1]
    assert "other.pdf" in issue["message"] and issue["difference"] == "10"
    assert issue["sources"][0]["page_numbers"] == [2]


def test_application_instances_are_isolated(tmp_path):
    first = create_app(APIConfig(temporary_storage_directory=tmp_path))
    second = create_app(APIConfig(temporary_storage_directory=tmp_path))
    with TestClient(first) as a, TestClient(second) as b:
        record = make_record()
        first.state.repository.create_document(record)
        assert a.get("/api/documents/search").json()["total"] == 1
        assert b.get("/api/documents/search").json()["total"] == 0
        assert b.get(f"/api/documents/{record.document_id}/status").status_code == 404


@pytest.mark.parametrize("status", list(JobStatus))
def test_search_filters_each_lifecycle_status(api, status):
    client, repo = api
    repo.create_document(make_record(status))
    result = client.get("/api/documents/search", params={"status": status.value})
    assert result.status_code == 200 and result.json()["total"] == 1
    assert result.json()["documents"][0]["status"] == status.value


def test_configured_pagination_and_file_alias(tmp_path):
    app = create_app(APIConfig(temporary_storage_directory=tmp_path,
                               default_search_page_size=2, max_search_page_size=3))
    with TestClient(app) as client:
        for name in ("a.jpg", "b.jpeg", "c.jpg"):
            record = make_record(name=name)
            record.file_type = "jpeg"
            app.state.repository.create_document(record)
        payload = client.get("/api/documents/search", params={"file_type": "JPG"}).json()
        assert payload["total"] == 3 and payload["limit"] == 2
        assert len(payload["documents"]) == 2
        assert client.get("/api/documents/search", params={"limit": 3}).status_code == 200
        assert client.get("/api/documents/search", params={"limit": 4}).status_code == 422


def test_unexpected_repository_failure_is_sanitized(api, monkeypatch):
    client, repo = api
    monkeypatch.setattr(repo, "search_snapshot", Mock(side_effect=RuntimeError("C:/private/secret")))
    response = client.get("/api/documents/search")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "INTERNAL_ERROR"
    assert "private" not in response.text and "secret" not in response.text


def test_upload_to_status_results_and_search_with_mocked_gemini(tmp_path, monkeypatch):
    import pymupdf
    from app.services.processing_service import process_job

    entered, release, finished = Event(), Event(), Event()

    def worker(repository, job_id):
        entered.set()
        assert release.wait(10)
        try:
            process_job(repository, job_id)
        finally:
            finished.set()

    client_stub = Mock()
    client_stub.models.count_tokens.return_value.total_tokens = 10
    monkeypatch.setattr("app.services.job_queue.process_job", worker)
    monkeypatch.setattr("app.services.processing_service.initialize_gemini_client", lambda **kwargs: client_stub)

    def extract(result, client, *, header_sheets):
        response = GeminiResponse(text=json.dumps({"invoices": [{
            "invoice_number": "TEST-0001", "supplier_name": "Synthetic Corp",
            "total": "12.34",
        }]}), metrics=ExtractionMetrics(api_requests=1, successful_requests=1))
        return real_extract_document(result, client, header_sheets=header_sheets,
                                     request_fn=lambda **kwargs: response)

    monkeypatch.setattr("app.services.processing_service.extract_document", extract)
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), "Synthetic Corp Invoice TEST-0001 payment information")
        content = pdf.tobytes()
    app = create_app(APIConfig(temporary_storage_directory=tmp_path))
    with TestClient(app) as client:
        upload = client.post("/api/documents/upload", files={"files": ("invoice.pdf", content)})
        assert upload.status_code == 202 and entered.wait(5)
        document_id = upload.json()["documents"][0]["document_id"]
        assert client.get(f"/api/documents/{document_id}/status").json()["status"] == "queued"
        assert client.get(f"/api/documents/{document_id}/results").status_code == 409
        assert client.get("/api/health").status_code == 200
        release.set()
        assert finished.wait(10)
        status = client.get(f"/api/documents/{document_id}/status").json()
        assert status["status"] == "completed" and status["validation_status"] == "requires_review"
        result = client.get(f"/api/documents/{document_id}/results").json()
        assert result["extraction"]["invoices"][0]["invoice_number"] == "TEST-0001"
        assert result["validation"]["requires_manual_review"]
        found = client.get("/api/documents/search", params={"q": "synthetic corp"}).json()
        assert found["total"] == 1 and found["documents"][0]["document_id"] == document_id
