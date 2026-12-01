"""Integration tests require an explicitly configured isolated PostgreSQL database."""

import os
from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
import pandas as pd
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError

from app.database.models import (
    Base, Batch, CorrectionHistory, Document, DocumentPage, ExtractionSnapshot,
    Invoice, InvoiceApproval, InvoiceLineItem, JobDocument, ProcessingAttempt,
    ProcessingJob, SearchChunk, SpreadsheetRow, SpreadsheetSheet, ValidationResult,
)
from app.database.session import create_database_engine, create_session_factory, session_scope
from app.database.tabular import decode_cell, encode_cell


@pytest.fixture(scope="module")
def engine():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to a separately created, migrated test database.")
    # Never silently run write tests against the application database.
    from sqlalchemy.engine import make_url
    database = make_url(url).database or ""
    if not database.startswith("docintel_test_"):
        pytest.fail("TEST_DATABASE_URL must name an isolated docintel_test_* database.")
    instance = create_database_engine(url)
    yield instance
    instance.dispose()


@pytest.fixture
def factory(engine):
    return create_session_factory(engine)


def create_graph(factory):
    with session_scope(factory) as session:
        batch = Batch(id=uuid4())
        session.add(batch)
        session.flush()
        document = Document(id=uuid4(), batch_id=batch.id, original_filename="invoice.pdf", file_size_bytes=500)
        job = ProcessingJob(id=uuid4(), batch_id=batch.id, status="processing")
        session.add_all([document, job])
        session.flush()
        session.add(JobDocument(job_id=job.id, document_id=document.id, position=0))
        attempt = ProcessingAttempt(id=uuid4(), document_id=document.id, job_id=job.id, attempt_number=1, status="processing")
        session.add(attempt)
        session.flush()
        snapshot = ExtractionSnapshot(id=uuid4(), document_id=document.id, attempt_id=attempt.id, revision=1, kind="current", payload={"invoices": []})
        session.add(snapshot)
        session.flush()
        return document.id, attempt.id, snapshot.id


def test_search_embedding_rejects_wrong_dimensions(factory):
    _, attempt_id, _ = create_graph(factory)
    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.add(SearchChunk(attempt_id=attempt_id, chunk_index=0,
                content="wrong dimensions", embedding_model="test", embedding=[1.0, 0.0]))


def test_migration_tables_and_vector_extension(engine):
    inspector = inspect(engine)
    assert set(Base.metadata.tables).issubset(inspector.get_table_names())
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT count(*) FROM pg_extension WHERE extname = 'vector'")) == 1
        assert connection.scalar(text("SELECT format_type(a.atttypid, a.atttypmod) FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid WHERE c.relname='search_chunks' AND a.attname='embedding'")) == "vector"


def test_uuid_page_and_spreadsheet_value_fidelity(factory):
    document_id, attempt_id, _ = create_graph(factory)
    with session_scope(factory) as session:
        session.add(DocumentPage(attempt_id=attempt_id, page_number=1, text="Original text"))
        sheet = SpreadsheetSheet(id=uuid4(), attempt_id=attempt_id, sheet_name="Records", sheet_index=1, columns=["Identifier", "Value", "Flag", "Missing"])
        session.add(sheet)
        session.flush()
        session.add(SpreadsheetRow(sheet_id=sheet.id, row_number=1, cells=["000123", 12, False, None]))
        session.add(SpreadsheetRow(sheet_id=sheet.id, row_number=2, cells=[None, None, None, None]))
        sheet_id = sheet.id
    with session_scope(factory) as session:
        assert session.get(Document, document_id).original_filename == "invoice.pdf"
        rows = session.scalars(select(SpreadsheetRow).where(SpreadsheetRow.sheet_id == sheet_id).order_by(SpreadsheetRow.row_number)).all()
        assert [row.cells for row in rows] == [["000123", 12, False, None], [None, None, None, None]]


def test_typed_spreadsheet_cells_round_trip_through_jsonb(factory):
    _, attempt_id, _ = create_graph(factory)
    values = ["00123", "", None, False, 0, 0.1, Decimal("12345678901234567890.123456789"), date(2026, 12, 1), datetime(2026, 12, 1, 12, 30), pd.Timestamp("2026-12-01 12:30:00.123456789"), pd.NA, pd.NaT]
    with session_scope(factory) as session:
        sheet = SpreadsheetSheet(id=uuid4(), attempt_id=attempt_id, sheet_name="Typed", sheet_index=1)
        session.add(sheet)
        session.flush()
        row = SpreadsheetRow(id=uuid4(), sheet_id=sheet.id, row_number=1, cells=[encode_cell(value) for value in values])
        session.add(row)
        row_id = row.id
    with session_scope(factory) as session:
        decoded = [decode_cell(value) for value in session.get(SpreadsheetRow, row_id).cells]
        assert decoded[:10] == values[:10]
        assert decoded[10] is pd.NA
        assert decoded[11] is pd.NaT
    with pytest.raises(TypeError):
        encode_cell(object())


def test_decimal_identity_duplicates_and_source_references(factory):
    _, _, snapshot_id = create_graph(factory)
    with session_scope(factory) as session:
        first = Invoice(id=uuid4(), snapshot_id=snapshot_id, invoice_index=0, supplier_name="  ACME   Ltd ", invoice_number="0001", total=Decimal("12345678901234567890.12345678901234567890"), sources=[{"page_numbers": [1]}])
        second = Invoice(id=uuid4(), snapshot_id=snapshot_id, invoice_index=1, supplier_name="acme ltd", invoice_number="0001")
        session.add_all([first, second])
        session.flush()
        session.add(InvoiceLineItem(invoice_id=first.id, line_item_index=0, quantity=Decimal("0.00001"), amount=Decimal("-2.50"), sources=[{"sheet_name": "Sheet1", "row_start": 2, "row_end": 2}]))
        first_id = first.id
    with session_scope(factory) as session:
        invoice = session.get(Invoice, first_id)
        assert invoice.normalized_supplier == "acme ltd"
        assert invoice.normalized_invoice_number == "0001"
        assert invoice.total == Decimal("12345678901234567890.12345678901234567890")
        assert invoice.sources == [{"page_numbers": [1]}]
        assert len(session.scalars(select(Invoice).where(Invoice.snapshot_id == snapshot_id)).all()) == 2


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity"])
def test_nonfinite_financial_values_are_rejected(factory, value):
    _, _, snapshot_id = create_graph(factory)
    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.add(Invoice(snapshot_id=snapshot_id, invoice_index=0, total=Decimal(value)))


def test_revision_validation_correction_and_approval_records(factory):
    document_id, _, snapshot_id = create_graph(factory)
    with session_scope(factory) as session:
        invoice = Invoice(id=uuid4(), snapshot_id=snapshot_id, invoice_index=0)
        session.add(invoice)
        session.flush()
        session.add_all([
            ValidationResult(document_id=document_id, revision=1, status="requires_review", payload={"issues": [{"code": "MISSING_FIELD"}]}),
            CorrectionHistory(document_id=document_id, revision=2, invoice_index=0, reason="Reviewed", changes={"total": {"previous": None, "new": "0.00"}}),
            InvoiceApproval(invoice_id=invoice.id, revision=2, approved=True),
        ])
    with session_scope(factory) as session:
        assert session.scalar(select(CorrectionHistory).where(CorrectionHistory.document_id == document_id)).changes["total"]["new"] == "0.00"
        assert session.scalar(select(InvoiceApproval).where(InvoiceApproval.invoice_id == invoice.id)).approved is True


def test_position_constraints_and_session_rollback(factory):
    document_id, attempt_id, _ = create_graph(factory)
    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.add(DocumentPage(attempt_id=attempt_id, page_number=0, text="bad"))
    with session_scope(factory) as session:
        assert session.get(Document, document_id) is not None
        assert session.scalar(select(DocumentPage).where(DocumentPage.attempt_id == attempt_id)) is None


def test_attempt_and_snapshot_must_belong_to_their_document(factory):
    first_document, first_attempt, _ = create_graph(factory)
    second_document, _, _ = create_graph(factory)
    with session_scope(factory) as session:
        first_job = session.get(ProcessingAttempt, first_attempt).job_id
    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.add(ProcessingAttempt(document_id=second_document, job_id=first_job, attempt_number=2, status="queued"))
    with pytest.raises(IntegrityError):
        with session_scope(factory) as session:
            session.add(ExtractionSnapshot(document_id=second_document, attempt_id=first_attempt, revision=2, kind="current", payload={}))
    assert first_document != second_document


def test_vector_round_trip_without_preselected_dimensions(factory):
    _, attempt_id, _ = create_graph(factory)
    with session_scope(factory) as session:
        chunk = SearchChunk(id=uuid4(), attempt_id=attempt_id, chunk_index=0, content="Example", embedding_model="test-model", embedding=[1.0, 0.0, 0.5] + [0.0] * 765)
        session.add(chunk)
        chunk_id = chunk.id
    with session_scope(factory) as session:
        assert list(session.get(SearchChunk, chunk_id).embedding) == [1.0, 0.0, 0.5] + [0.0] * 765


def test_missing_database_url_is_rejected(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValueError, match="DATABASE_URL"):
        create_database_engine()
