"""Regression tests for backend credential lookup and safe processing failures."""

from pathlib import Path
from threading import Event
from unittest.mock import Mock
from uuid import UUID

import pymupdf
from fastapi.testclient import TestClient

from app.config import APIConfig, gemini_api_key
from app.main import create_app
from app.services.processing_service import process_job


def invoice_pdf() -> bytes:
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text(
            (72, 72), "Synthetic invoice TEST-001 Supplier Example Total 100.00 USD"
        )
        return pdf.tobytes()


def test_repository_root_env_lookup_and_environment_precedence(monkeypatch, tmp_path):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text('GEMINI_API_KEY="fixture-key"\n', encoding="utf-8")
    from dotenv import dotenv_values
    calls = []

    def fake_values(path, **kwargs):
        calls.append(path)
        return dotenv_values(env_file, **kwargs)

    monkeypatch.setattr("app.config.dotenv_values", fake_values)
    assert gemini_api_key() == "fixture-key"
    assert calls == [Path(__file__).resolve().parents[2] / ".env"]
    monkeypatch.setenv("GEMINI_API_KEY", "environment-key")
    assert gemini_api_key() == "environment-key"
    monkeypatch.setenv("GEMINI_API_KEY", "")
    assert gemini_api_key() == ""
    assert len(calls) == 1


def test_missing_configuration_reports_safe_stage_and_logs(tmp_path, monkeypatch, caplog):
    done = Event()

    def run(repo, job_id):
        try:
            process_job(repo, job_id)
        finally:
            done.set()

    monkeypatch.setattr("app.services.job_queue.process_job", run)
    monkeypatch.setattr("app.services.processing_service.gemini_api_key", lambda: None)
    monkeypatch.setattr(
        "app.services.processing_service.initialize_gemini_client",
        Mock(side_effect=ValueError("secret-value C:/private/path")),
    )
    app = create_app(APIConfig(temporary_storage_directory=tmp_path))
    with TestClient(app) as client:
        content = invoice_pdf()
        upload = client.post("/api/documents/upload", files={"files": ("invoice.pdf", content)})
        assert upload.status_code == 202 and done.wait(10)
        document_id = UUID(upload.json()["documents"][0]["document_id"])
        record = app.state.repository.get_document(document_id)
        assert app.state.repository.read_file(document_id) == content
        assert app.state.repository.get_processed(document_id).status.value == "success"
        assert record.current_extraction.errors[-1].error_code == "GEMINI_UNAVAILABLE"
        status = client.get(f"/api/documents/{document_id}/status")
        assert status.status_code == 200 and status.json()["status"] == "failed"
        assert status.json()["validation_status"] == "not_validated"
        assert status.json()["error"]["code"] == "GEMINI_CONFIGURATION_ERROR"
        assert "secret-value" not in status.text and "private" not in status.text
        assert client.get(f"/api/documents/{document_id}/results").status_code == 409
        assert "stage=ai_extraction" in caplog.text
        assert "secret-value" not in caplog.text and "private" not in caplog.text


def test_root_env_absence_and_blank_key_are_safe(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr("app.config.dotenv_values", lambda *args, **kwargs: {})
    assert gemini_api_key() is None
    monkeypatch.setattr("app.config.dotenv_values", lambda *args, **kwargs: {"GEMINI_API_KEY": ""})
    assert gemini_api_key() == ""


def test_extraction_exception_reports_extraction_stage(tmp_path, monkeypatch, caplog):
    done = Event()

    def run(repo, job_id):
        try:
            process_job(repo, job_id)
        finally:
            done.set()

    monkeypatch.setattr("app.services.job_queue.process_job", run)
    monkeypatch.setattr("app.services.processing_service.gemini_api_key", lambda: "fixture")
    monkeypatch.setattr("app.services.processing_service.initialize_gemini_client", lambda **kwargs: object())
    monkeypatch.setattr("app.services.processing_service.extract_document", Mock(side_effect=RuntimeError("secret exception")))
    app = create_app(APIConfig(temporary_storage_directory=tmp_path))
    with TestClient(app) as client:
        upload = client.post("/api/documents/upload", files={"files": ("invoice.pdf", invoice_pdf())})
        assert upload.status_code == 202 and done.wait(10)
        document_id = upload.json()["documents"][0]["document_id"]
        status = client.get(f"/api/documents/{document_id}/status").json()
        assert status["status"] == "failed"
        assert status["error"]["code"] == "EXTRACTION_INCOMPLETE"
        assert "stage=ai_extraction code=EXTRACTION_ERROR" in caplog.text
        assert "secret exception" not in caplog.text
