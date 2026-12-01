"""PostgreSQL implementation of the existing document repository protocol."""

from hashlib import blake2b, sha256
from pathlib import Path
from threading import RLock
from uuid import UUID

from sqlalchemy import String, cast, delete, exists, func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.ai_extraction.models import InvoiceExtractionResult
from app.api.schemas import DocumentStatusResponse, SearchDocument
from app.database import models as db
from app.database.processed_codec import decode_processed, encode_processed
from app.database.search_projection import search_terms
from app.database.session import create_database_engine, create_session_factory, session_scope
from app.document_processing.models import DocumentResult
from app.document_processing.tabular_models import TabularResult
from app.storage.models import CorrectionRecord, DocumentRecord, InvoiceApprovalRecord, JobStatus, ProcessingJob, SafeError, utc_now
from app.validation.models import DocumentValidationResult, ValidationIssueCode
from app.validation.duplicate_detection import detect_duplicate_invoices
from app.validation.pipeline import validate_documents
from app.api.errors import OperationError


class PostgreSQLDocumentRepository:
    """Store independent snapshots in PostgreSQL and UUID-named originals on disk."""

    def __init__(self, database_url: str, storage_directory: Path):
        self.engine = create_database_engine(database_url)
        self.factory = create_session_factory(self.engine)
        self.directory = Path(storage_directory).resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self._lock = RLock()
        self._batch_locks = {}
        self._worker_lease = None
        self._created_uploads = set()

    @staticmethod
    def _id(value: UUID) -> UUID:
        if not isinstance(value, UUID):
            raise ValueError("Expected a UUID identifier.")
        return value

    def _path(self, document_id: UUID) -> Path:
        return self.directory / str(self._id(document_id))

    @staticmethod
    def _latest(session: Session, model, document_id: UUID, **filters):
        query = select(model).where(model.document_id == document_id).filter_by(**filters)
        return session.scalar(query.order_by(model.revision.desc()).limit(1))

    def _read_record(self, session: Session, row: db.Document) -> DocumentRecord:
        state = row.state_payload
        corrections = session.scalars(select(db.CorrectionHistory).where(db.CorrectionHistory.document_id == row.id).order_by(db.CorrectionHistory.revision)).all()
        approvals = session.execute(select(db.InvoiceApproval, db.Invoice.invoice_index).join(db.Invoice, db.InvoiceApproval.invoice_id == db.Invoice.id).join(db.ExtractionSnapshot, db.Invoice.snapshot_id == db.ExtractionSnapshot.id).where(db.ExtractionSnapshot.document_id == row.id).order_by(db.InvoiceApproval.revision, db.InvoiceApproval.created_at)).all()
        return DocumentRecord(
            document_id=row.id, batch_id=row.batch_id, original_filename=row.original_filename,
            stored_file_reference=row.stored_file_reference, file_type=row.file_type,
            content_hash=row.content_hash,
            file_size_bytes=row.file_size_bytes, status=row.status, current_stage=row.current_stage,
            processing_attempt=row.processing_attempt, created_at=row.created_at,
            updated_at=row.updated_at, processing_started_at=row.processing_started_at,
            processing_completed_at=row.processing_completed_at, error=row.error,
            original_extraction=InvoiceExtractionResult.model_validate(state["original_extraction"]) if state.get("original_extraction") else None,
            current_extraction=InvoiceExtractionResult.model_validate(state["current_extraction"]) if state.get("current_extraction") else None,
            validation_result=DocumentValidationResult.model_validate(state["validation_result"]) if state.get("validation_result") else None,
            validation_status=row.validation_status, result_revision=row.result_revision,
            correction_history=[CorrectionRecord(revision=item.revision, changed_at=item.created_at, changes=item.changes, invoice_index=item.invoice_index, line_item_indexes=item.line_item_indexes, reason=item.reason) for item in corrections],
            approval_history=[InvoiceApprovalRecord(invoice_index=index, revision=item.revision, reviewed_revision=item.details.get("reviewed_revision", item.revision), approved=item.approved, changed_at=item.created_at, reason=item.details.get("reason", "")) for item, index in approvals],
            header_sheets=row.header_sheets, attempt_history=state.get("attempt_history", []),
        )

    def _record(self, session: Session, document_id: UUID, *, lock: bool = False) -> db.Document:
        statement = select(db.Document).where(db.Document.id == self._id(document_id))
        if lock:
            statement = statement.with_for_update()
        row = session.scalar(statement)
        if row is None:
            raise KeyError(document_id)
        return row

    def create_document(self, record: DocumentRecord) -> DocumentRecord:
        with session_scope(self.factory) as session:
            session.execute(insert(db.Batch).values(id=record.batch_id).on_conflict_do_nothing(index_elements=[db.Batch.id]))
            if session.get(db.Document, record.document_id):
                raise ValueError("Document already exists.")
            session.add(db.Document(id=record.document_id, batch_id=record.batch_id, original_filename=record.original_filename, file_size_bytes=record.file_size_bytes, file_type=record.file_type, status=record.status.value, header_sheets=record.header_sheets, search_terms=[record.original_filename.casefold()], created_at=record.created_at, updated_at=record.updated_at))
        return record.model_copy(deep=True)

    def get_document(self, document_id: UUID) -> DocumentRecord:
        with session_scope(self.factory) as session:
            return self._read_record(session, self._record(session, document_id))

    def get_document_status(self, document_id: UUID) -> DocumentStatusResponse:
        record = self.get_document(document_id)
        return DocumentStatusResponse(document_id=record.document_id, batch_id=record.batch_id, filename=record.original_filename, file_type=record.file_type, status=record.status, stage=record.current_stage, attempt=record.processing_attempt, validation_status=record.validation_status, created_at=record.created_at, started_at=record.processing_started_at, updated_at=record.updated_at, completed_at=record.processing_completed_at, error=record.error)

    def list_documents(self) -> list[DocumentRecord]:
        with session_scope(self.factory) as session:
            return [self._read_record(session, row) for row in session.scalars(select(db.Document).order_by(db.Document.created_at, db.Document.id)).all()]

    def get_batch_documents(self, batch_id: UUID) -> list[DocumentRecord]:
        with session_scope(self.factory) as session:
            return [self._read_record(session, row) for row in session.scalars(select(db.Document).where(db.Document.batch_id == self._id(batch_id)).order_by(db.Document.created_at, db.Document.id)).all()]

    def _ensure_attempt(self, session: Session, record: DocumentRecord) -> db.ProcessingAttempt | None:
        if record.processing_attempt < 1:
            return None
        attempt = session.scalar(select(db.ProcessingAttempt).where(db.ProcessingAttempt.document_id == record.document_id, db.ProcessingAttempt.attempt_number == record.processing_attempt))
        if attempt is None:
            job = session.scalar(select(db.ProcessingJob).join(db.JobDocument).where(db.JobDocument.document_id == record.document_id, db.ProcessingJob.status.in_(["processing", "queued"])).order_by(db.ProcessingJob.created_at.desc()).limit(1))
            if job is None:
                raise ValueError("Document attempt has no admitted job.")
            attempt = db.ProcessingAttempt(document_id=record.document_id, job_id=job.id, attempt_number=record.processing_attempt, status=record.status.value)
            session.add(attempt)
            session.flush()
        attempt.status = record.status.value
        attempt.started_at = record.processing_started_at
        attempt.completed_at = record.processing_completed_at
        return attempt

    @staticmethod
    def _save_snapshot(session: Session, record: DocumentRecord, attempt: db.ProcessingAttempt, kind: str, extraction: InvoiceExtractionResult) -> None:
        exists = session.scalar(select(db.ExtractionSnapshot.id).where(db.ExtractionSnapshot.document_id == record.document_id, db.ExtractionSnapshot.revision == record.result_revision, db.ExtractionSnapshot.kind == kind))
        if exists:
            return
        snapshot = db.ExtractionSnapshot(document_id=record.document_id, attempt_id=attempt.id, revision=record.result_revision, kind=kind, payload=extraction.model_dump(mode="json", exclude_computed_fields=True))
        session.add(snapshot)
        session.flush()
        for index, invoice in enumerate(extraction.invoices):
            row = db.Invoice(snapshot_id=snapshot.id, invoice_index=index, invoice_number=invoice.invoice_number, invoice_date=invoice.invoice_date, supplier_name=invoice.supplier_name, customer_name=invoice.customer_name, subtotal=invoice.subtotal, tax=invoice.tax, total=invoice.total, currency=invoice.currency, sources=[source.model_dump(mode="json") for source in invoice.sources], issues=[issue.model_dump(mode="json") for issue in invoice.issues])
            session.add(row)
            session.flush()
            for line_index, line in enumerate(invoice.line_items):
                session.add(db.InvoiceLineItem(invoice_id=row.id, line_item_index=line_index, description=line.description, quantity=line.quantity, unit_price=line.unit_price, amount=line.amount, sources=[source.model_dump(mode="json") for source in line.sources], issues=[issue.model_dump(mode="json") for issue in line.issues]))

    def _write_record(self, session: Session, record: DocumentRecord, *, update_time: bool = True) -> None:
        row = self._record(session, record.document_id, lock=True)
        if record.result_revision < row.result_revision:
            raise ValueError("Result revision cannot move backwards.")
        row.original_filename = record.original_filename
        row.stored_file_reference = record.stored_file_reference
        if record.content_hash is not None:
            row.content_hash = record.content_hash
        row.file_type = record.file_type
        row.file_size_bytes = record.file_size_bytes
        row.status = record.status.value
        row.current_stage = record.current_stage.value if record.current_stage else None
        row.processing_attempt = record.processing_attempt
        row.result_revision = record.result_revision
        row.validation_status = record.validation_status.value if record.validation_status else None
        row.header_sheets = list(record.header_sheets)
        row.state_payload = {
            "original_extraction": record.original_extraction.model_dump(mode="json", exclude_computed_fields=True) if record.original_extraction else None,
            "current_extraction": record.current_extraction.model_dump(mode="json", exclude_computed_fields=True) if record.current_extraction else None,
            "validation_result": record.validation_result.model_dump(mode="json", exclude_computed_fields=True) if record.validation_result else None,
            "attempt_history": record.attempt_history,
        }
        row.error = record.error.model_dump(mode="json") if record.error else None
        row.processing_started_at = record.processing_started_at
        row.processing_completed_at = record.processing_completed_at
        row.updated_at = utc_now() if update_time else record.updated_at
        attempt = self._ensure_attempt(session, record)
        if record.attempt_history:
            for history in record.attempt_history:
                previous = session.scalar(select(db.ProcessingAttempt).where(db.ProcessingAttempt.document_id == record.document_id, db.ProcessingAttempt.attempt_number == history["attempt"]))
                if previous:
                    previous.details = {**previous.details, "history": history}
        if attempt and record.result_revision:
            if record.original_extraction:
                self._save_snapshot(session, record, attempt, "original", record.original_extraction)
            if record.current_extraction:
                self._save_snapshot(session, record, attempt, "current", record.current_extraction)
        if record.validation_result and record.result_revision:
            existing = session.scalar(select(db.ValidationResult.id).where(db.ValidationResult.document_id == record.document_id, db.ValidationResult.revision == record.result_revision))
            if not existing:
                session.add(db.ValidationResult(document_id=record.document_id, revision=record.result_revision, status=record.validation_result.status.value, payload=record.validation_result.model_dump(mode="json", exclude_computed_fields=True)))
        for item in record.correction_history:
            existing = session.scalar(select(db.CorrectionHistory.id).where(db.CorrectionHistory.document_id == record.document_id, db.CorrectionHistory.revision == item.revision))
            if not existing:
                session.add(db.CorrectionHistory(document_id=record.document_id, revision=item.revision, invoice_index=item.invoice_index, reason=item.reason, changes=item.changes, line_item_indexes=item.line_item_indexes, created_at=item.changed_at))
        self._refresh_search_terms(session, row)

    @staticmethod
    def _refresh_search_terms(session: Session, row: db.Document) -> None:
        session.flush()
        attempt = session.scalar(select(db.ProcessingAttempt).where(
            db.ProcessingAttempt.document_id == row.id,
            db.ProcessingAttempt.details.has_key("processed"),
        ).order_by(db.ProcessingAttempt.attempt_number.desc()).limit(1))
        row.search_terms = search_terms(row.original_filename,
            row.state_payload.get("current_extraction"),
            attempt.details.get("processed") if attempt else None)

    def update_document(self, record: DocumentRecord) -> DocumentRecord:
        with session_scope(self.factory) as session:
            row = self._record(session, record.document_id, lock=True)
            if record.result_revision < row.result_revision:
                # A cross-batch publication may update duplicate findings while
                # this worker is advancing its lifecycle stage.
                current = self._read_record(session, row)
                for name in ("status", "current_stage", "processing_attempt", "processing_started_at", "processing_completed_at", "error"):
                    setattr(current, name, getattr(record, name))
                record = current
            self._write_record(session, record)
        return self.get_document(record.document_id)

    def restore_document(self, record: DocumentRecord) -> None:
        with session_scope(self.factory) as session:
            self._write_record(session, record, update_time=False)

    @staticmethod
    def _lock_duplicate_publication(session: Session) -> None:
        """Serialize duplicate-sensitive publications until transaction end."""
        key = int.from_bytes(blake2b(b"docintel-duplicates-v1", digest_size=8).digest(), "big", signed=True)
        session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})

    def _publish_reconciled(self, session: Session, records: list[DocumentRecord],
                            expected: dict[UUID, int] | None = None,
                            correction: bool = False,
                            approval: tuple[UUID, int, str, int] | None = None) -> list[UUID]:
        """Publish current snapshots and all changed duplicate findings together."""
        self._lock_duplicate_publication(session)
        rows = session.scalars(select(db.Document).order_by(db.Document.id).with_for_update()).all()
        existing = {row.id: self._read_record(session, row) for row in rows}
        original = {document_id: record.model_copy(deep=True) for document_id, record in existing.items()}
        incoming = {record.document_id: record for record in records}
        if any(document_id not in existing for document_id in incoming):
            raise KeyError("Unknown document.")
        for document_id, version in (expected or {}).items():
            current = existing[document_id]
            if current.result_revision != version:
                if correction:
                    raise OperationError(409, "REVISION_CONFLICT", "The result revision has changed.")
                if document_id in incoming and current.result_revision > version:
                    incoming[document_id].result_revision += current.result_revision - version
                else:
                    raise ValueError("Document revision changed during processing.")
        current = {**existing, **incoming}
        eligible = [record for record in current.values()
                    if record.current_extraction is not None and record.validation_result is not None]
        extractions = [record.current_extraction for record in current.values()
                       if record.current_extraction is not None]
        duplicates = detect_duplicate_invoices(extractions)
        writes = set(incoming)
        affected = set()
        for record in eligible:
            validation = record.validation_result
            before = validation.model_copy(deep=True)
            for invoice in validation.invoices:
                invoice.issues = [issue for issue in invoice.issues
                                  if issue.code != ValidationIssueCode.DUPLICATE_INVOICE]
                invoice.issues.extend(duplicates.get((str(record.document_id), invoice.invoice_index), ()))
            record.validation_status = validation.status
            if validation != before:
                writes.add(record.document_id)
                if record.result_revision == existing[record.document_id].result_revision:
                    record.result_revision += 1
        if correction:
            for document_id, record in incoming.items():
                previous = original[document_id]
                if len(record.correction_history) == len(previous.correction_history) and (approval is None or document_id != approval[0]):
                    record.result_revision = previous.result_revision + int(record.validation_result != previous.validation_result)
        events = []
        for document_id, previous in original.items():
            latest = {event.invoice_index: event for event in previous.approval_history}
            record = current[document_id]
            for index, event in latest.items():
                if not event.approved:
                    continue
                old_invoices = previous.current_extraction.invoices if previous.current_extraction else []
                new_invoices = record.current_extraction.invoices if record.current_extraction else []
                old_validation = previous.validation_result
                new_validation = record.validation_result
                old_findings = next((item.issues for item in old_validation.invoices if item.invoice_index == index), None) if old_validation else None
                new_findings = next((item.issues for item in new_validation.invoices if item.invoice_index == index), None) if new_validation else None
                if (index >= len(new_invoices) or index >= len(old_invoices) or old_invoices[index] != new_invoices[index]
                        or old_findings != new_findings or (old_validation.issues if old_validation else None) != (new_validation.issues if new_validation else None)
                        or (old_validation.extraction_status if old_validation else None) != (new_validation.extraction_status if new_validation else None)):
                    # A removed invoice still has its historical snapshot; record
                    # the invalidation on that snapshot below.
                    if record.result_revision == previous.result_revision:
                        record.result_revision += 1
                    writes.add(document_id)
                    events.append((document_id, index, False, event.reviewed_revision, "Invoice data or validation changed"))
        if approval is not None:
            document_id, index, reason, reviewed_revision = approval
            record = current[document_id]
            validation = record.validation_result
            invoice_validation = next((item for item in validation.invoices if item.invoice_index == index), None) if validation else None
            if (not validation or validation.extraction_status.value != "success" or validation.issues
                    or not invoice_validation or invoice_validation.issues):
                raise OperationError(409, "APPROVAL_BLOCKED", "Resolve validation issues before approval.")
            events = [event for event in events if event[:2] != (document_id, index)]
            events.append((document_id, index, True, reviewed_revision, reason))
        for document_id in writes:
            record, previous = current[document_id], original[document_id]
            if record.result_revision != previous.result_revision:
                affected.add(document_id)
        for document_id in sorted(writes, key=str):
            self._write_record(session, current[document_id])
        session.flush()
        for document_id, index, approved, reviewed_revision, reason in events:
            record = current[document_id]
            invoice = session.scalar(select(db.Invoice).join(db.ExtractionSnapshot).where(
                db.ExtractionSnapshot.document_id == document_id, db.ExtractionSnapshot.kind == "current",
                db.Invoice.invoice_index == index).order_by(db.ExtractionSnapshot.revision.desc()).limit(1))
            if invoice is None:
                raise ValueError("Invoice snapshot unavailable for approval history.")
            session.add(db.InvoiceApproval(invoice_id=invoice.id, revision=record.result_revision,
                approved=approved, details={"reviewed_revision": reviewed_revision, "reason": reason}))
        return sorted(affected, key=str)

    def publish_documents(self, records: list[DocumentRecord]) -> list[UUID]:
        with session_scope(self.factory) as session:
            return self._publish_reconciled(session, records)

    def publish_correction(self, records: list[DocumentRecord], expected: dict[UUID, int],
                           approval: tuple[UUID, int, str, int] | None = None) -> list[UUID]:
        with session_scope(self.factory) as session:
            return self._publish_reconciled(session, records, expected, correction=True, approval=approval)

    def begin_batch_operation(self, batch_id: UUID) -> bool:
        key = int.from_bytes(blake2b(self._id(batch_id).bytes, digest_size=8).digest(), "big", signed=True)
        with self._lock:
            if batch_id in self._batch_locks:
                return False
            connection = self.engine.connect()
            if not connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": key}):
                connection.close()
                return False
            self._batch_locks[batch_id] = (connection, key)
            return True

    def end_batch_operation(self, batch_id: UUID) -> None:
        with self._lock:
            held = self._batch_locks.pop(batch_id, None)
            if held:
                connection, key = held
                try:
                    connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
                finally:
                    connection.close()

    @staticmethod
    def _create_job(session: Session, job: ProcessingJob) -> None:
        if session.get(db.ProcessingJob, job.job_id):
            raise ValueError("Job already exists.")
        session.add(db.ProcessingJob(id=job.job_id, batch_id=job.batch_id, status=job.status.value, is_reprocessing=job.is_reprocessing, created_at=job.created_at, updated_at=job.updated_at))
        session.flush()
        for index, document_id in enumerate(job.document_ids):
            session.add(db.JobDocument(job_id=job.job_id, document_id=document_id, position=index))
        session.flush()

    def create_job(self, job: ProcessingJob) -> ProcessingJob:
        with session_scope(self.factory) as session:
            self._create_job(session, job)
        return job.model_copy(deep=True)

    def admit_reprocessing(self, job: ProcessingJob, record: DocumentRecord) -> None:
        """Commit the new job and queued attempt together before scheduling."""
        with session_scope(self.factory) as session:
            self._create_job(session, job)
            self._write_record(session, record)

    def _read_job(self, session: Session, job_id: UUID) -> ProcessingJob:
        row = session.get(db.ProcessingJob, self._id(job_id))
        if row is None:
            raise KeyError(job_id)
        ids = list(session.scalars(select(db.JobDocument.document_id).where(db.JobDocument.job_id == job_id).order_by(db.JobDocument.position)))
        return ProcessingJob(job_id=row.id, batch_id=row.batch_id, document_ids=ids, status=row.status, created_at=row.created_at, updated_at=row.updated_at, started_at=row.started_at, completed_at=row.completed_at, is_reprocessing=row.is_reprocessing)

    def get_job(self, job_id: UUID) -> ProcessingJob:
        with session_scope(self.factory) as session:
            return self._read_job(session, job_id)

    @staticmethod
    def _write_job(session: Session, job: ProcessingJob) -> None:
        row = session.get(db.ProcessingJob, job.job_id, with_for_update=True)
        if row is None:
            raise KeyError(job.job_id)
        row.status, row.started_at, row.completed_at = job.status.value, job.started_at, job.completed_at
        row.updated_at = utc_now()

    def update_job(self, job: ProcessingJob) -> ProcessingJob:
        with session_scope(self.factory) as session:
            self._write_job(session, job)
        return self.get_job(job.job_id)

    def remove_job(self, job_id: UUID) -> None:
        with session_scope(self.factory) as session:
            session.execute(delete(db.ProcessingJob).where(db.ProcessingJob.id == self._id(job_id)))

    def open_upload(self, document_id: UUID):
        self.get_document(document_id)
        handle = self._path(document_id).open("xb")
        with self._lock:
            self._created_uploads.add(document_id)
        return handle

    def store_file(self, document_id: UUID, content: bytes) -> str:
        if not isinstance(content, bytes):
            raise TypeError("Original file content must be bytes.")
        with self.open_upload(document_id) as handle:
            handle.write(content)
        record = self.get_document(document_id)
        record.stored_file_reference = str(document_id)
        record.content_hash = sha256(content).hexdigest()
        self.update_document(record)
        return str(document_id)

    def read_file(self, document_id: UUID) -> bytes:
        self.get_document(document_id)
        return self._path(document_id).read_bytes()

    def rollback_upload(self, document_ids: list[UUID], job_id: UUID) -> None:
        with session_scope(self.factory) as session:
            session.execute(delete(db.ProcessingJob).where(db.ProcessingJob.id == self._id(job_id)))
            for document_id in document_ids:
                session.execute(delete(db.Document).where(db.Document.id == self._id(document_id)))
        for document_id in document_ids:
            with self._lock:
                owned = document_id in self._created_uploads
                self._created_uploads.discard(document_id)
            if owned:
                self._path(document_id).unlink(missing_ok=True)

    def _store_processed(self, session: Session, document_id: UUID, result: DocumentResult | TabularResult) -> None:
        record = self._read_record(session, self._record(session, document_id))
        attempt = self._ensure_attempt(session, record)
        if attempt is None:
            raise ValueError("Processing attempt is not registered.")
        payload = encode_processed(result)
        attempt.details = {**attempt.details, "processed": payload}
        if isinstance(result, DocumentResult):
            for page in result.pages:
                session.add(db.DocumentPage(attempt_id=attempt.id, page_number=page.page_number, text=page.text, details=page.model_dump(mode="json", exclude_computed_fields=True)))
        else:
            for index, sheet in enumerate(payload["sheets"], 1):
                row = db.SpreadsheetSheet(attempt_id=attempt.id, sheet_name=sheet["name"], sheet_index=index, columns=sheet["columns"], details={"index": sheet["index"]})
                session.add(row)
                session.flush()
                for row_number, values in enumerate(sheet["values"], 1):
                    session.add(db.SpreadsheetRow(sheet_id=row.id, row_number=row_number, cells=values))
        self._refresh_search_terms(session, self._record(session, document_id, lock=True))

    def store_processed(self, document_id: UUID, result: DocumentResult | TabularResult) -> None:
        with session_scope(self.factory) as session:
            self._store_processed(session, document_id, result)

    def get_processed(self, document_id: UUID) -> DocumentResult | TabularResult:
        with session_scope(self.factory) as session:
            attempt = session.scalar(select(db.ProcessingAttempt).where(db.ProcessingAttempt.document_id == self._id(document_id), db.ProcessingAttempt.details.has_key("processed")).order_by(db.ProcessingAttempt.attempt_number.desc()).limit(1))
            if attempt is None:
                raise KeyError(document_id)
            return decode_processed(attempt.details["processed"])

    def update_batch(self, records: list[DocumentRecord], job: ProcessingJob, processed_updates=None,
                     expected_revisions=None) -> None:
        with session_scope(self.factory) as session:
            self._publish_reconciled(session, records, expected_revisions)
            for document_id, result in (processed_updates or {}).items():
                self._store_processed(session, document_id, result)
            self._write_job(session, job)

    def search_snapshot(self) -> list[tuple[SearchDocument, tuple[str, ...]]]:
        with session_scope(self.factory) as session:
            session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            admitted = exists(select(db.JobDocument.document_id).where(db.JobDocument.document_id == db.Document.id))
            records = [self._read_record(session, row) for row in session.scalars(select(db.Document).where(admitted).order_by(db.Document.created_at, db.Document.id)).all()]
            processed_by_id = {}
            for record in records:
                attempt = session.scalar(select(db.ProcessingAttempt).where(db.ProcessingAttempt.document_id == record.document_id, db.ProcessingAttempt.details.has_key("processed")).order_by(db.ProcessingAttempt.attempt_number.desc()).limit(1))
                if attempt:
                    processed_by_id[record.document_id] = decode_processed(attempt.details["processed"])
        snapshots = []
        for record in records:
            terms = [record.original_filename]
            processed = processed_by_id.get(record.document_id)
            if processed:
                if isinstance(processed, DocumentResult):
                    terms.extend(page.text for page in processed.pages if page.text)
                else:
                    terms.extend(str(value) for frame in processed.dataframes.values() for row in frame.itertuples(index=False, name=None) for value in row if value is not None)
            if record.current_extraction:
                for invoice in record.current_extraction.invoices:
                    terms.extend(value for value in (invoice.invoice_number, invoice.supplier_name, invoice.customer_name) if value)
                    terms.extend(line.description for line in invoice.line_items if line.description)
            summary = SearchDocument(document_id=record.document_id, batch_id=record.batch_id, filename=record.original_filename, file_type=record.file_type, file_size=record.file_size_bytes, status=record.status, validation_status=record.validation_status, invoice_count=len(record.current_extraction.invoices) if record.current_extraction else 0, validation_issue_count=record.validation_result.issue_count if record.validation_result else 0, attempt=record.processing_attempt, created_at=record.created_at, updated_at=record.updated_at)
            snapshots.append((summary, tuple(terms)))
        return snapshots

    def _backfill_content_hashes(self) -> None:
        """Hash retained originals created before content hashes were stored."""
        with session_scope(self.factory) as session:
            ids = session.scalars(select(db.Document.id).where(
                db.Document.content_hash.is_(None), db.Document.stored_file_reference.is_not(None))).all()
        for document_id in ids:
            digest = sha256()
            try:
                with self._path(document_id).open('rb') as original:
                    for chunk in iter(lambda: original.read(1024 * 1024), b''):
                        digest.update(chunk)
            except OSError:
                continue
            with session_scope(self.factory) as session:
                row = session.scalar(select(db.Document).where(db.Document.id == document_id).with_for_update())
                if row is not None and row.content_hash is None:
                    row.content_hash = digest.hexdigest()

    def search_page(self, *, keyword: str, file_type: str | None, status,
                    validation_status, batch_id: UUID | None, limit: int, offset: int,
                    deduplicate: bool = False):
        """Filter, count and page a consistent PostgreSQL snapshot."""
        filters = [exists(select(db.JobDocument.document_id).where(
            db.JobDocument.document_id == db.Document.id))]
        if file_type is not None:
            filters.append(db.Document.file_type == file_type)
        if status is not None:
            filters.append(db.Document.status == status.value)
        if validation_status is not None:
            filters.append(db.Document.validation_status == validation_status.value)
        if batch_id is not None:
            filters.append(db.Document.batch_id == batch_id)
        if keyword:
            filters.append(text("EXISTS (SELECT 1 FROM jsonb_array_elements_text(documents.search_terms) AS term(value) WHERE strpos(term.value, :keyword) > 0)"))
        if deduplicate:
            self._backfill_content_hashes()
        with session_scope(self.factory) as session:
            session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            parameters = {"keyword": keyword} if keyword else {}
            if deduplicate:
                candidates = select(db.Document.id.label('document_id'), func.row_number().over(
                    partition_by=func.coalesce(db.Document.content_hash, cast(db.Document.id, String)),
                    order_by=(db.Document.created_at.asc(), db.Document.id.asc())).label('position')
                ).where(*filters).subquery()
                chosen = select(candidates.c.document_id).where(candidates.c.position == 1)
                filters = [db.Document.id.in_(chosen)]
            total = session.scalar(select(func.count()).select_from(db.Document).where(*filters).params(**parameters))
            rows = session.scalars(select(db.Document).where(*filters).order_by(
                db.Document.created_at.desc(), db.Document.id.asc()).limit(limit).offset(offset).params(**parameters)).all()
            documents = []
            for row in rows:
                record = self._read_record(session, row)
                documents.append(SearchDocument(document_id=record.document_id, batch_id=record.batch_id,
                    filename=record.original_filename, file_type=record.file_type,
                    file_size=record.file_size_bytes, status=record.status,
                    validation_status=record.validation_status,
                    invoice_count=len(record.current_extraction.invoices) if record.current_extraction else 0,
                    validation_issue_count=record.validation_result.issue_count if record.validation_result else 0,
                    attempt=record.processing_attempt, created_at=record.created_at, updated_at=record.updated_at))
            return total, documents

    def semantic_search_page(self, *, vector: list[float], file_type: str | None, status,
                             validation_status, batch_id: UUID | None, limit: int, offset: int,
                             deduplicate: bool = False):
        """Rank each document by its closest current compatible chunk."""
        from app.services.search_embeddings import EMBEDDING_MODEL
        distance = db.SearchChunk.embedding.cosine_distance(vector)
        filters = [db.SearchChunk.embedding.is_not(None),
                   db.SearchChunk.embedding_model == EMBEDDING_MODEL,
                   db.SearchChunk.embedding_version == func.concat("revision:", db.Document.result_revision),
                   db.ProcessingAttempt.attempt_number == db.Document.processing_attempt,
                   db.Document.status.in_(("completed", "partial_success"))]
        if file_type is not None:
            filters.append(db.Document.file_type == file_type)
        if status is not None:
            filters.append(db.Document.status == status.value)
        if validation_status is not None:
            filters.append(db.Document.validation_status == validation_status.value)
        if batch_id is not None:
            filters.append(db.Document.batch_id == batch_id)
        ranked = (select(db.Document.id.label("document_id"), func.min(distance).label("distance"))
            .join(db.ProcessingAttempt, db.ProcessingAttempt.document_id == db.Document.id)
            .join(db.SearchChunk, db.SearchChunk.attempt_id == db.ProcessingAttempt.id)
            .where(*filters).group_by(db.Document.id).subquery())
        if deduplicate:
            self._backfill_content_hashes()
            candidates = (select(ranked.c.document_id, ranked.c.distance,
                func.row_number().over(
                    partition_by=func.coalesce(db.Document.content_hash, cast(db.Document.id, String)),
                    order_by=(db.Document.created_at.asc(), db.Document.id.asc())).label('position'))
                .join(db.Document, db.Document.id == ranked.c.document_id).subquery())
            ranked = select(candidates.c.document_id, candidates.c.distance).where(
                candidates.c.position == 1).subquery()
        with session_scope(self.factory) as session:
            session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            total = session.scalar(select(func.count()).select_from(ranked))
            rows = session.scalars(select(db.Document).join(ranked, ranked.c.document_id == db.Document.id)
                .order_by(ranked.c.distance, db.Document.created_at.desc(), db.Document.id.asc())
                .limit(limit).offset(offset)).all()
            documents = []
            for row in rows:
                record = self._read_record(session, row)
                documents.append(SearchDocument(document_id=record.document_id, batch_id=record.batch_id,
                    filename=record.original_filename, file_type=record.file_type,
                    file_size=record.file_size_bytes, status=record.status,
                    validation_status=record.validation_status,
                    invoice_count=len(record.current_extraction.invoices) if record.current_extraction else 0,
                    validation_issue_count=record.validation_result.issue_count if record.validation_result else 0,
                    attempt=record.processing_attempt, created_at=record.created_at, updated_at=record.updated_at))
            return total, documents

    def recover_jobs(self) -> list[ProcessingJob]:
        """Hold a single-worker lease, fail interrupted jobs, and return queued jobs."""
        key = int.from_bytes(blake2b(b"docintel-worker-v1", digest_size=8).digest(), "big", signed=True)
        connection = self.engine.connect()
        if not connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": key}):
            connection.close()
            raise RuntimeError("A database worker is already running.")
        self._worker_lease = (connection, key)
        abandoned = []
        with session_scope(self.factory) as session:
            self._lock_duplicate_publication(session)
            admitted = exists(select(db.JobDocument.document_id).where(db.JobDocument.document_id == db.Document.id))
            for row in session.scalars(select(db.Document).where(~admitted)).all():
                if row.stored_file_reference == str(row.id):
                    abandoned.append(row.id)
                session.delete(row)
            interrupted = session.scalars(select(db.ProcessingJob).where(db.ProcessingJob.status == "processing").with_for_update()).all()
            affected_batches = set()
            for row in interrupted:
                job = self._read_job(session, row.id)
                affected_batches.add(job.batch_id)
                for document_id in job.document_ids:
                    record = self._read_record(session, self._record(session, document_id, lock=True))
                    if record.status in (JobStatus.QUEUED, JobStatus.PROCESSING):
                        active_approvals = {item.invoice_index: item for item in record.approval_history}
                        active_approvals = {index: item for index, item in active_approvals.items() if item.approved}
                        record.status = JobStatus.FAILED
                        record.current_stage = None
                        record.processing_completed_at = utc_now()
                        record.error = SafeError(code="PROCESSING_INTERRUPTED", message="Document processing was interrupted.")
                        record.original_extraction = None
                        record.current_extraction = None
                        record.validation_result = None
                        record.validation_status = None
                        if active_approvals:
                            record.result_revision += 1
                        self._write_record(session, record)
                        for index, event in active_approvals.items():
                            invoice = session.scalar(select(db.Invoice).join(db.ExtractionSnapshot).where(
                                db.ExtractionSnapshot.document_id == document_id,
                                db.ExtractionSnapshot.kind == "current", db.Invoice.invoice_index == index
                            ).order_by(db.ExtractionSnapshot.revision.desc()).limit(1))
                            if invoice is None:
                                raise ValueError("Invoice snapshot unavailable for approval history.")
                            session.add(db.InvoiceApproval(invoice_id=invoice.id, revision=record.result_revision,
                                approved=False, details={"reviewed_revision": event.reviewed_revision,
                                                         "reason": "Processing was interrupted"}))
                job.status = JobStatus.FAILED
                job.completed_at = utc_now()
                self._write_job(session, job)
            for batch_id in affected_batches:
                rows = session.scalars(select(db.Document).where(db.Document.batch_id == batch_id)).all()
                siblings = [self._read_record(session, row) for row in rows]
                usable = [record for record in siblings if record.current_extraction is not None]
                try:
                    validation = validate_documents([record.current_extraction for record in usable]) if usable else None
                    results = {UUID(item.document_id): item for item in validation.documents} if validation else {}
                except Exception:
                    results = {}
                for record in usable:
                    updated = results.get(record.document_id)
                    if updated != record.validation_result:
                        record.validation_result = updated
                        record.validation_status = updated.status if updated else None
                        record.result_revision += 1
                        self._write_record(session, record)
            queued = session.scalars(select(db.ProcessingJob.id).where(db.ProcessingJob.status == "queued").order_by(db.ProcessingJob.created_at)).all()
            jobs = [self._read_job(session, job_id) for job_id in queued]
            self._publish_reconciled(session, [])
        for document_id in abandoned:
            self._path(document_id).unlink(missing_ok=True)
        return jobs

    def close(self) -> None:
        for batch_id in list(self._batch_locks):
            self.end_batch_operation(batch_id)
        if self._worker_lease:
            connection, key = self._worker_lease
            try:
                connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
            finally:
                connection.close()
                self._worker_lease = None
        self.engine.dispose()
