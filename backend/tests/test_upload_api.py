"""Upload admission, background execution, and batch processing tests."""

import threading
import json
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from unittest.mock import Mock
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app.ai_extraction.models import InvoiceData, InvoiceExtractionResult
from app.ai_extraction.models import ExtractionMetrics
from app.ai_extraction.gemini_client import GeminiResponse
from app.ai_extraction.pipeline import extract_document as real_extract_document
from app.config import APIConfig
from app.document_processing.models import DocumentMetadata, DocumentResult, ProcessingStatus
from app.main import create_app
from app.services.processing_service import process_job
from app.storage.models import DocumentRecord, JobStatus, ProcessingJob
from app.storage.temporary import TemporaryDocumentRepository


@pytest.fixture
def fake_worker(monkeypatch):
    monkeypatch.setattr("app.services.job_queue.process_job", lambda *args: None)


@pytest.mark.parametrize(("filename", "content"), [
    ("invoice.PDF", b"%PDF-1.4 synthetic"),
    ("invoice.jpg", b"\xff\xd8\xffrest"),
    ("invoice.jpeg", b"\xff\xd8\xffrest"),
    ("invoice.png", b"\x89PNG\r\n\x1a\nrest"),
    ("invoice.tif", b"II\x2a\x00rest"),
    ("invoice.tiff", b"MM\x00\x2arest"),
    ("invoice.xls", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1rest"),
    ("invoice.xlsx", b"PK\x03\x04rest"),
    ("invoice.csv", b"name,total\nfirst,10\n"),
])
def test_upload_supported_formats(tmp_path, fake_worker, filename, content):
    app = create_app(APIConfig(temporary_storage_directory=tmp_path))
    with TestClient(app) as client:
        response = client.post("/api/documents/upload", files=[("files", (filename, content))])
        assert response.status_code == 202
        payload = response.json()
        assert payload["total_documents"] == 1
        assert payload["documents"][0]["filename"] == filename
        assert payload["documents"][0]["status"] == "queued"
        document_id = UUID(payload["documents"][0]["document_id"])
        assert app.state.repository.read_file(document_id) == content
        assert app.state.repository.get_job(UUID(payload["job_id"])).document_ids == [document_id]
        assert "/api/documents/upload" in client.get("/openapi.json").json()["paths"]


def test_upload_duplicate_names_are_distinct(tmp_path, fake_worker):
    app = create_app(APIConfig(temporary_storage_directory=tmp_path))
    with TestClient(app) as client:
        response = client.post("/api/documents/upload", files=[
            ("files", ("../same.pdf", b"%PDF-first")),
            ("files", ("../same.pdf", b"%PDF-second")),
        ])
        assert response.status_code == 202
        records = response.json()["documents"]
        assert records[0]["document_id"] != records[1]["document_id"]
        assert all(item["filename"] == "../same.pdf" for item in records)
        assert [app.state.repository.read_file(UUID(item["document_id"])) for item in records] == [
            b"%PDF-first", b"%PDF-second"
        ]


def test_explicit_sheet_headers_are_stored_by_index(tmp_path, fake_worker):
    app = create_app(APIConfig(temporary_storage_directory=tmp_path))
    with TestClient(app) as client:
        response = client.post(
            "/api/documents/upload",
            files=[("files", ("a.csv", b"name,total\na,10\n"))],
            data={"header_sheets_by_index": '{"0": ["a"]}'},
        )
        assert response.status_code == 202
        record = app.state.repository.get_document(UUID(response.json()["documents"][0]["document_id"]))
        assert record.header_sheets == ["a"]
        response = client.post(
            "/api/documents/upload",
            files=[("files", ("a.csv", b"name,total\na,10\n"))],
            data={"header_sheets_by_index": '{"4": ["a"]}'},
        )
        assert response.status_code == 400
        assert len(app.state.repository.list_documents()) == 1


@pytest.mark.parametrize(
    ("form_data", "expected_headers"),
    [(None, []), ({"header_sheets_by_index": ""}, []),
     ({"header_sheets_by_index": '{"1": ["Invoices"]}'}, ["Invoices"])],
)
def test_swagger_upload_schema_and_multiple_file_contract(
    tmp_path, fake_worker, form_data, expected_headers
):
    app = create_app(APIConfig(temporary_storage_directory=tmp_path))
    with TestClient(app) as client:
        schema = client.get("/openapi.json").json()
        body = schema["paths"]["/api/documents/upload"]["post"]["requestBody"]
        reference = body["content"]["multipart/form-data"]["schema"]["$ref"]
        upload = schema["components"]["schemas"][reference.rsplit("/", 1)[-1]]
        assert upload["properties"]["files"]["items"] == {
            "type": "string", "format": "binary"
        }
        assert upload["properties"]["files"]["type"] == "array"
        assert upload["properties"]["header_sheets_by_index"]["default"] == ""
        assert upload["required"] == ["files"]
        response = client.post(
            "/api/documents/upload",
            files=[("files", ("first.pdf", b"%PDF-first")),
                   ("files", ("second.xlsx", b"PK\x03\x04second"))],
            data=form_data,
        )
        assert response.status_code == 202
        documents = response.json()["documents"]
        assert [item["filename"] for item in documents] == ["first.pdf", "second.xlsx"]
        record = app.state.repository.get_document(UUID(documents[1]["document_id"]))
        assert record.header_sheets == expected_headers


@pytest.mark.parametrize(("files", "status"), [
    ([('files', ('empty.pdf', b''))], 400),
    ([('files', ('file.txt', b'text'))], 415),
    ([('files', ('bad.pdf', b'not pdf'))], 415),
    ([('files', ('bad.csv', b'%PDF-1.4'))], 415),
    ([('files', ('ok.pdf', b'%PDF-good')), ('files', ('bad.pdf', b''))], 400),
])
def test_invalid_upload_rolls_back(tmp_path, fake_worker, files, status):
    app = create_app(APIConfig(temporary_storage_directory=tmp_path))
    with TestClient(app) as client:
        response = client.post("/api/documents/upload", files=files)
        assert response.status_code == status
        assert app.state.repository.list_documents() == []
        assert list(app.state.repository.directory.iterdir()) == []
        assert client.post("/api/documents/upload").status_code == 422


def test_size_and_count_limits(tmp_path, fake_worker):
    app = create_app(APIConfig(
        temporary_storage_directory=tmp_path, max_files_per_upload=2,
        max_file_size=12, max_total_upload_size=18,
    ))
    with TestClient(app) as client:
        for files in [
            [("files", ("a.pdf", b"%PDF-12345678"))],
            [("files", ("a.pdf", b"%PDF-12345")), ("files", ("b.pdf", b"%PDF-12345"))],
            [("files", (f"{i}.pdf", b"%PDF-")) for i in range(3)],
        ]:
            assert client.post("/api/documents/upload", files=files).status_code == 413
            assert app.state.repository.list_documents() == []
            assert list(app.state.repository.directory.iterdir()) == []


def test_storage_and_scheduling_failures_roll_back(tmp_path, fake_worker):
    app = create_app(APIConfig(temporary_storage_directory=tmp_path))
    with TestClient(app, raise_server_exceptions=False) as client:
        with patch.object(app.state.repository, "open_upload", side_effect=OSError("private path")):
            response = client.post("/api/documents/upload", files={"files": ("a.pdf", b"%PDF-x")})
        assert response.status_code == 500
        assert "private path" not in response.text
        assert app.state.repository.list_documents() == []
        with patch.object(app.state.job_queue, "schedule", side_effect=RuntimeError("down")):
            response = client.post("/api/documents/upload", files={"files": ("a.pdf", b"%PDF-x")})
        assert response.status_code == 503
        assert app.state.repository.list_documents() == []
        assert list(app.state.repository.directory.iterdir()) == []


def test_queue_is_bounded_and_event_loop_responsive(tmp_path, monkeypatch):
    started, release, finished = threading.Event(), threading.Event(), threading.Event()

    def slow_worker(repository, job_id):
        started.set()
        assert release.wait(10)
        finished.set()

    monkeypatch.setattr("app.services.job_queue.process_job", slow_worker)
    app = create_app(APIConfig(temporary_storage_directory=tmp_path, max_queued_batch_jobs=1))
    with TestClient(app) as client:
        first = client.post("/api/documents/upload", files={"files": ("a.pdf", b"%PDF-a")})
        assert first.status_code == 202 and started.wait(5)
        assert client.get("/api/health").status_code == 200
        second = client.post("/api/documents/upload", files={"files": ("b.pdf", b"%PDF-b")})
        assert second.status_code == 202
        third = client.post("/api/documents/upload", files={"files": ("c.pdf", b"%PDF-c")})
        assert third.status_code == 503
        assert len(app.state.repository.list_documents()) == 2
        release.set()
        assert finished.wait(5)


def test_processing_service_uses_ids_and_batch_validation(tmp_path, monkeypatch):
    repo = TemporaryDocumentRepository(tmp_path)
    try:
        batch = uuid4()
        records = [DocumentRecord(batch_id=batch, original_filename="same.pdf", file_size_bytes=6) for _ in range(2)]
        for record in records:
            repo.create_document(record)
            repo.store_file(record.document_id, b"%PDF-a")
        job = ProcessingJob(batch_id=batch, document_ids=[r.document_id for r in records])
        repo.create_job(job)

        def process(filename, content, document_id):
            return DocumentResult(document_id=document_id, filename=filename, file_type="pdf",
                                  status=ProcessingStatus.SUCCESS,
                                  metadata=DocumentMetadata(file_size_bytes=len(content)))

        def extract(result, client, *, header_sheets):
            return InvoiceExtractionResult(
                document_id=result.document_id, filename=result.filename, file_type=result.file_type,
                status=ProcessingStatus.SUCCESS,
                invoices=[InvoiceData(invoice_number="001", supplier_name="Same supplier")],
            )

        monkeypatch.setattr("app.services.processing_service.process_document", process)
        monkeypatch.setattr("app.services.processing_service.initialize_gemini_client", lambda **kwargs: object())
        monkeypatch.setattr("app.services.processing_service.extract_document", extract)
        process_job(repo, job.job_id)
        assert repo.get_job(job.job_id).status == JobStatus.COMPLETED
        for record in records:
            stored = repo.get_document(record.document_id)
            assert stored.status == JobStatus.COMPLETED
            assert stored.current_extraction.document_id == str(record.document_id)
            assert stored.validation_result.document_id == str(record.document_id)
            assert stored.validation_status.value == "requires_review"
            assert any(issue.code.value == "DUPLICATE_INVOICE"
                       for issue in stored.validation_result.invoices[0].issues)
            assert repo.get_processed(record.document_id).document_id == str(record.document_id)
    finally:
        repo.close()


def test_actual_pdf_excel_processing_and_mocked_gemini(tmp_path, monkeypatch):
    import pandas as pd
    import pymupdf

    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), "Invoice 001 Supplier Example Customer Example")
        pdf_content = pdf.tobytes()
    with BytesIO() as buffer:
        with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
            pd.DataFrame([["Invoice", "Total"], ["001", "10"]]).to_excel(
                writer, index=False, header=False, sheet_name="Invoices"
            )
        excel_content = buffer.getvalue()
    repo = TemporaryDocumentRepository(tmp_path)
    try:
        batch = uuid4()
        docs = [
            DocumentRecord(batch_id=batch, original_filename="a.pdf", file_size_bytes=len(pdf_content)),
            DocumentRecord(batch_id=batch, original_filename="b.xlsx", file_size_bytes=len(excel_content), header_sheets=["Invoices"]),
        ]
        for record, content in zip(docs, [pdf_content, excel_content]):
            repo.create_document(record)
            repo.store_file(record.document_id, content)
        job = ProcessingJob(batch_id=batch, document_ids=[doc.document_id for doc in docs])
        repo.create_job(job)
        client = Mock()
        client.models.count_tokens.return_value.total_tokens = 100
        monkeypatch.setattr("app.services.processing_service.initialize_gemini_client", lambda **kwargs: client)
        prompts = []

        def extraction(result, client, *, header_sheets):
            prompts.append(header_sheets)
            amount = "10" if result.file_type == "pdf" else "12"
            response = GeminiResponse(
                text=json.dumps({"invoices": [{"invoice_number": "001", "supplier_name": "Example", "currency": "USD", "total": amount}]}),
                metrics=ExtractionMetrics(api_requests=1, successful_requests=1),
            )
            return real_extract_document(result, client, header_sheets=header_sheets,
                                         request_fn=lambda **kwargs: response)

        monkeypatch.setattr("app.services.processing_service.extract_document", extraction)
        process_job(repo, job.job_id)
        assert repo.get_job(job.job_id).status == JobStatus.COMPLETED
        assert prompts == [set(), {"Invoices"}]
        for doc in docs:
            record = repo.get_document(doc.document_id)
            assert record.current_extraction.invoices[0].sources
            assert record.status == JobStatus.COMPLETED
            codes = {issue.code.value for issue in record.validation_result.invoices[0].issues}
            assert {"DUPLICATE_INVOICE", "CROSS_DOCUMENT_MISMATCH"} <= codes
    finally:
        repo.close()


@pytest.mark.parametrize("validation_fails", [False, True])
def test_failed_and_partial_documents_remain_terminal(tmp_path, monkeypatch, validation_fails):
    repo = TemporaryDocumentRepository(tmp_path)
    try:
        batch = uuid4()
        docs = [DocumentRecord(batch_id=batch, original_filename=f"{i}.pdf", file_size_bytes=6) for i in range(2)]
        for record in docs:
            repo.create_document(record)
            repo.store_file(record.document_id, b"%PDF-a")
        job = ProcessingJob(batch_id=batch, document_ids=[doc.document_id for doc in docs])
        repo.create_job(job)

        def process(filename, content, document_id):
            if document_id == str(docs[0].document_id):
                raise RuntimeError("sensitive details")
            return DocumentResult(document_id=document_id, filename=filename, file_type="pdf",
                                  status=ProcessingStatus.PARTIAL_SUCCESS,
                                  metadata=DocumentMetadata(file_size_bytes=len(content)))

        monkeypatch.setattr("app.services.processing_service.process_document", process)
        monkeypatch.setattr("app.services.processing_service.initialize_gemini_client", lambda **kwargs: object())
        monkeypatch.setattr("app.services.processing_service.extract_document", lambda result, client, **kwargs: InvoiceExtractionResult(
            document_id=result.document_id, filename=result.filename, status=ProcessingStatus.PARTIAL_SUCCESS,
            invoices=[InvoiceData(invoice_number="001")],
        ))
        if validation_fails:
            monkeypatch.setattr("app.services.processing_service.validate_documents", Mock(side_effect=RuntimeError("secret")))
        process_job(repo, job.job_id)
        first, second = [repo.get_document(doc.document_id) for doc in docs]
        assert first.status == JobStatus.FAILED
        assert second.status == JobStatus.PARTIAL_SUCCESS
        assert repo.get_job(job.job_id).status == JobStatus.PARTIAL_SUCCESS
        assert second.current_extraction.invoices[0].invoice_number == "001"
        assert all(item.processing_completed_at for item in (first, second))
        if validation_fails:
            assert second.error.code == "VALIDATION_FAILED"
        else:
            assert second.validation_result is not None
    finally:
        repo.close()


def test_concurrent_uploads_cannot_overfill_queue(tmp_path, monkeypatch):
    started, release = threading.Event(), threading.Event()
    def worker(repository, job_id):
        started.set()
        assert release.wait(10)
    monkeypatch.setattr("app.services.job_queue.process_job", worker)
    app = create_app(APIConfig(temporary_storage_directory=tmp_path, max_queued_batch_jobs=1))
    with TestClient(app) as client:
        assert client.post("/api/documents/upload", files={"files": ("first.pdf", b"%PDF-a")}).status_code == 202
        assert started.wait(5)
        def send(index):
            return client.post("/api/documents/upload", files={"files": (f"{index}.pdf", b"%PDF-a")}).status_code
        with ThreadPoolExecutor(max_workers=5) as pool:
            statuses = list(pool.map(send, range(5)))
        assert statuses.count(202) == 1
        assert statuses.count(503) == 4
        assert len(app.state.repository.list_documents()) == 2
        release.set()


def test_request_body_is_bounded_before_full_multipart_parse(tmp_path, fake_worker):
    app = create_app(APIConfig(
        temporary_storage_directory=tmp_path, max_file_size=10,
        max_total_upload_size=10, max_files_per_upload=1,
    ))
    with TestClient(app) as client:
        response = client.post(
            "/api/documents/upload",
            files={"files": ("huge.pdf", b"%PDF-" + b"x" * (2 * 1024 * 1024))},
        )
        assert response.status_code == 413
        assert app.state.repository.list_documents() == []


def test_multipart_parser_file_limit_is_reported_as_413(tmp_path, fake_worker):
    app = create_app(APIConfig(temporary_storage_directory=tmp_path))
    with TestClient(app) as client:
        files = [("files", (f"{index}.pdf", b"%PDF-a")) for index in range(1001)]
        response = client.post("/api/documents/upload", files=files)
        assert response.status_code == 413
        assert app.state.repository.list_documents() == []


def test_queue_worker_recovers_after_exception_and_prevents_rescheduling(tmp_path, monkeypatch):
    completed = threading.Event()
    calls = []

    def worker(repository, job_id):
        calls.append(job_id)
        if len(calls) == 1:
            raise RuntimeError("unexpected")
        completed.set()

    monkeypatch.setattr("app.services.job_queue.process_job", worker)
    app = create_app(APIConfig(temporary_storage_directory=tmp_path))
    with TestClient(app) as client:
        first = client.post("/api/documents/upload", files={"files": ("a.pdf", b"%PDF-a")})
        second = client.post("/api/documents/upload", files={"files": ("b.pdf", b"%PDF-b")})
        assert first.status_code == second.status_code == 202
        assert completed.wait(5)
        first_job = app.state.repository.get_job(UUID(first.json()["job_id"]))
        assert first_job.status == JobStatus.FAILED
        first_record = app.state.repository.get_document(UUID(first.json()["documents"][0]["document_id"]))
        assert first_record.status == JobStatus.FAILED
        with pytest.raises(ValueError, match="already scheduled"):
            app.state.job_queue.schedule(UUID(first.json()["job_id"]))


def test_shutdown_waits_for_active_processing_before_cleanup(tmp_path, monkeypatch):
    started, release, exited = threading.Event(), threading.Event(), threading.Event()
    paths = []

    def worker(repository, job_id):
        paths.append(repository.directory)
        started.set()
        assert release.wait(10)
        assert repository.directory.exists()
        assert repository.list_documents()

    monkeypatch.setattr("app.services.job_queue.process_job", worker)
    app = create_app(APIConfig(temporary_storage_directory=tmp_path))

    def run_client():
        with TestClient(app) as client:
            assert client.post("/api/documents/upload", files={"files": ("a.pdf", b"%PDF-a")}).status_code == 202
            assert started.wait(5)
        exited.set()

    thread = threading.Thread(target=run_client)
    thread.start()
    assert started.wait(5)
    assert paths[0].exists()
    assert not exited.is_set()
    release.set()
    thread.join(10)
    assert not thread.is_alive()
    assert exited.is_set()
    assert not paths[0].exists()


def test_missing_gemini_credentials_mark_all_documents_failed_without_losing_task1_details(tmp_path, monkeypatch):
    from app.document_processing.models import ProcessingError

    repo = TemporaryDocumentRepository(tmp_path)
    try:
        batch = uuid4()
        record = DocumentRecord(batch_id=batch, original_filename="a.pdf", file_size_bytes=6)
        repo.create_document(record)
        repo.store_file(record.document_id, b"%PDF-a")
        job = ProcessingJob(batch_id=batch, document_ids=[record.document_id])
        repo.create_job(job)
        monkeypatch.setattr("app.services.processing_service.process_document", lambda filename, content, document_id: DocumentResult(
            document_id=document_id, filename=filename, status=ProcessingStatus.PARTIAL_SUCCESS,
            metadata=DocumentMetadata(file_size_bytes=len(content)), warnings=["OCR warning"],
            errors=[ProcessingError(error_code="OCR", stage="ocr", message="Page issue")],
        ))
        monkeypatch.setattr("app.services.processing_service.initialize_gemini_client", Mock(side_effect=ValueError("missing key")))
        process_job(repo, job.job_id)
        result = repo.get_document(record.document_id)
        assert result.status == JobStatus.FAILED
        assert result.current_extraction.warnings == ["OCR warning"]
        assert [error.error_code for error in result.current_extraction.errors] == ["OCR", "GEMINI_UNAVAILABLE"]
        assert result.validation_result is not None
        assert repo.get_job(job.job_id).status == JobStatus.FAILED
    finally:
        repo.close()
