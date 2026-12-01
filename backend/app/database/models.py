"""PostgreSQL persistence schema; application services still use temporary storage."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, ForeignKeyConstraint, Index,
    Integer, Numeric, String, Text, UniqueConstraint, event, func, text as sql_text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.validation.duplicate_detection import normalize_invoice_identity


class Base(DeclarativeBase):
    """Metadata used by Alembic and database sessions."""


class IdMixin:
    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)


class CreatedMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Batch(IdMixin, CreatedMixin, Base):
    __tablename__ = "batches"


class Document(IdMixin, CreatedMixin, Base):
    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint("file_size_bytes >= 0", name="ck_documents_size"),
        CheckConstraint("result_revision >= 0 AND processing_attempt >= 0", name="ck_documents_revision_attempt"),
        CheckConstraint("status IN ('queued','processing','completed','partial_success','failed')", name="ck_documents_status"),
        Index("ix_documents_batch_created", "batch_id", "created_at"),
        Index("ix_documents_status_validation", "status", "validation_status"),
        Index("ix_documents_content_hash", "content_hash"),
    )
    batch_id: Mapped[UUID] = mapped_column(ForeignKey("batches.id", ondelete="CASCADE"), nullable=False)
    original_filename: Mapped[str] = mapped_column(Text, nullable=False)
    stored_file_reference: Mapped[str | None] = mapped_column(Text)
    content_hash: Mapped[str | None] = mapped_column(String(64))
    file_type: Mapped[str | None] = mapped_column(String(16))
    file_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, server_default="queued")
    current_stage: Mapped[str | None] = mapped_column(String(32))
    processing_attempt: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    result_revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    validation_status: Mapped[str | None] = mapped_column(String(32))
    header_sheets: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=sql_text("'[]'::jsonb"))
    state_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=sql_text("'{}'::jsonb"))
    search_terms: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=sql_text("'[]'::jsonb"))
    error: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    processing_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    processing_completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


Index("ix_documents_created_id", Document.created_at.desc(), Document.id)


class ProcessingJob(IdMixin, CreatedMixin, Base):
    __tablename__ = "processing_jobs"
    __table_args__ = (CheckConstraint("status IN ('queued','processing','completed','partial_success','failed')", name="ck_jobs_status"), Index("ix_jobs_batch_status", "batch_id", "status"))
    batch_id: Mapped[UUID] = mapped_column(ForeignKey("batches.id", ondelete="CASCADE"), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, server_default="queued")
    is_reprocessing: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class JobDocument(Base):
    __tablename__ = "job_documents"
    job_id: Mapped[UUID] = mapped_column(ForeignKey("processing_jobs.id", ondelete="CASCADE"), primary_key=True)
    document_id: Mapped[UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    __table_args__ = (CheckConstraint("position >= 0", name="ck_job_document_position"), UniqueConstraint("job_id", "position", name="uq_job_document_position"))


class ProcessingAttempt(IdMixin, CreatedMixin, Base):
    __tablename__ = "processing_attempts"
    __table_args__ = (
        UniqueConstraint("document_id", "attempt_number", name="uq_document_attempt"),
        UniqueConstraint("id", "document_id", name="uq_attempt_id_document"),
        ForeignKeyConstraint(["job_id", "document_id"], ["job_documents.job_id", "job_documents.document_id"], name="fk_attempt_job_document", ondelete="CASCADE"),
        CheckConstraint("attempt_number >= 1", name="ck_attempt_number"),
    )
    document_id: Mapped[UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    job_id: Mapped[UUID] = mapped_column(ForeignKey("processing_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=sql_text("'{}'::jsonb"))


class DocumentPage(IdMixin, Base):
    __tablename__ = "document_pages"
    __table_args__ = (UniqueConstraint("attempt_id", "page_number", name="uq_attempt_page"), CheckConstraint("page_number >= 1", name="ck_page_number"))
    attempt_id: Mapped[UUID] = mapped_column(ForeignKey("processing_attempts.id", ondelete="CASCADE"), nullable=False, index=True)
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=sql_text("'{}'::jsonb"))


class SpreadsheetSheet(IdMixin, Base):
    __tablename__ = "spreadsheet_sheets"
    __table_args__ = (UniqueConstraint("attempt_id", "sheet_index", name="uq_attempt_sheet_index"), UniqueConstraint("attempt_id", "sheet_name", name="uq_attempt_sheet_name"), CheckConstraint("sheet_index >= 1", name="ck_sheet_index"))
    attempt_id: Mapped[UUID] = mapped_column(ForeignKey("processing_attempts.id", ondelete="CASCADE"), nullable=False, index=True)
    sheet_name: Mapped[str] = mapped_column(Text, nullable=False)
    sheet_index: Mapped[int] = mapped_column(Integer, nullable=False)
    columns: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=sql_text("'[]'::jsonb"))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=sql_text("'{}'::jsonb"))


class SpreadsheetRow(IdMixin, Base):
    __tablename__ = "spreadsheet_rows"
    __table_args__ = (UniqueConstraint("sheet_id", "row_number", name="uq_sheet_row_number"), CheckConstraint("row_number >= 1", name="ck_spreadsheet_row_number"), CheckConstraint("jsonb_typeof(cells) = 'array'", name="ck_spreadsheet_cells_array"))
    sheet_id: Mapped[UUID] = mapped_column(ForeignKey("spreadsheet_sheets.id", ondelete="CASCADE"), nullable=False, index=True)
    row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    cells: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)


class ExtractionSnapshot(IdMixin, CreatedMixin, Base):
    __tablename__ = "extraction_snapshots"
    __table_args__ = (
        UniqueConstraint("document_id", "revision", "kind", name="uq_document_revision_kind"),
        ForeignKeyConstraint(["attempt_id", "document_id"], ["processing_attempts.id", "processing_attempts.document_id"], name="fk_snapshot_attempt_document", ondelete="CASCADE"),
        CheckConstraint("revision >= 1", name="ck_snapshot_revision"),
        CheckConstraint("kind IN ('original','current')", name="ck_snapshot_kind"),
    )
    document_id: Mapped[UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    attempt_id: Mapped[UUID] = mapped_column(ForeignKey("processing_attempts.id", ondelete="CASCADE"), nullable=False, index=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


class Invoice(IdMixin, Base):
    __tablename__ = "invoices"
    __table_args__ = (
        UniqueConstraint("snapshot_id", "invoice_index", name="uq_snapshot_invoice_index"),
        CheckConstraint("invoice_index >= 0", name="ck_invoice_index"),
        *(CheckConstraint(
            f"{column} IS NULL OR {column} NOT IN "
            "('NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric)",
            name=f"ck_invoice_{column}_finite",
        ) for column in ("subtotal", "tax", "total")),
        Index("ix_invoice_normalized_identity", "normalized_supplier", "normalized_invoice_number"),
    )
    snapshot_id: Mapped[UUID] = mapped_column(ForeignKey("extraction_snapshots.id", ondelete="CASCADE"), nullable=False, index=True)
    invoice_index: Mapped[int] = mapped_column(Integer, nullable=False)
    invoice_number: Mapped[str | None] = mapped_column(Text)
    invoice_date: Mapped[date | None] = mapped_column(Date)
    supplier_name: Mapped[str | None] = mapped_column(Text)
    customer_name: Mapped[str | None] = mapped_column(Text)
    normalized_supplier: Mapped[str | None] = mapped_column(Text)
    normalized_invoice_number: Mapped[str | None] = mapped_column(Text)
    subtotal: Mapped[Decimal | None] = mapped_column(Numeric(asdecimal=True))
    tax: Mapped[Decimal | None] = mapped_column(Numeric(asdecimal=True))
    total: Mapped[Decimal | None] = mapped_column(Numeric(asdecimal=True))
    currency: Mapped[str | None] = mapped_column(Text)
    sources: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=sql_text("'[]'::jsonb"))
    issues: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=sql_text("'[]'::jsonb"))


@event.listens_for(Invoice, "before_insert")
@event.listens_for(Invoice, "before_update")
def _normalize_invoice(mapper: Any, connection: Any, target: Invoice) -> None:
    target.normalized_supplier = normalize_invoice_identity(target.supplier_name)
    target.normalized_invoice_number = normalize_invoice_identity(target.invoice_number)


class InvoiceLineItem(IdMixin, Base):
    __tablename__ = "invoice_line_items"
    __table_args__ = (
        UniqueConstraint("invoice_id", "line_item_index", name="uq_invoice_line_index"),
        CheckConstraint("line_item_index >= 0", name="ck_line_item_index"),
        *(CheckConstraint(
            f"{column} IS NULL OR {column} NOT IN "
            "('NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric)",
            name=f"ck_line_item_{column}_finite",
        ) for column in ("quantity", "unit_price", "amount")),
    )
    invoice_id: Mapped[UUID] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, index=True)
    line_item_index: Mapped[int] = mapped_column(Integer, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(asdecimal=True))
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric(asdecimal=True))
    amount: Mapped[Decimal | None] = mapped_column(Numeric(asdecimal=True))
    sources: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=sql_text("'[]'::jsonb"))
    issues: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=sql_text("'[]'::jsonb"))


class ValidationResult(IdMixin, CreatedMixin, Base):
    __tablename__ = "validation_results"
    __table_args__ = (UniqueConstraint("document_id", "revision", name="uq_validation_document_revision"), CheckConstraint("revision >= 1", name="ck_validation_revision"))
    document_id: Mapped[UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


class CorrectionHistory(IdMixin, CreatedMixin, Base):
    __tablename__ = "correction_history"
    __table_args__ = (UniqueConstraint("document_id", "revision", name="uq_correction_document_revision"), CheckConstraint("revision >= 1 AND invoice_index >= 0", name="ck_correction_revision_index"))
    document_id: Mapped[UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    invoice_index: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    changes: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    line_item_indexes: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=sql_text("'[]'::jsonb"))


class InvoiceApproval(IdMixin, CreatedMixin, Base):
    __tablename__ = "invoice_approvals"
    __table_args__ = (UniqueConstraint("invoice_id", "revision", name="uq_invoice_approval_revision"), CheckConstraint("revision >= 1", name="ck_approval_revision"))
    invoice_id: Mapped[UUID] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, index=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    approved: Mapped[bool] = mapped_column(Boolean, nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=sql_text("'{}'::jsonb"))


class SearchChunk(IdMixin, CreatedMixin, Base):
    __tablename__ = "search_chunks"
    __table_args__ = (UniqueConstraint("attempt_id", "chunk_index", name="uq_attempt_chunk_index"), CheckConstraint("chunk_index >= 0", name="ck_chunk_index"), CheckConstraint("embedding IS NULL OR vector_dims(embedding) = 768", name="ck_search_embedding_dimensions"))
    attempt_id: Mapped[UUID] = mapped_column(ForeignKey("processing_attempts.id", ondelete="CASCADE"), nullable=False, index=True)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    sources: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=sql_text("'[]'::jsonb"))
    embedding_model: Mapped[str | None] = mapped_column(Text)
    embedding_version: Mapped[str | None] = mapped_column(Text)
    embedding: Mapped[Any | None] = mapped_column(Vector())
