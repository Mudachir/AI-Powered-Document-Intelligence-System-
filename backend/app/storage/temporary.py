"""Process-local metadata and isolated temporary original files.

This repository is for one process only. Shutdown removes its private directory;
restarts lose metadata, and abnormal termination may leave temporary files behind.
"""

from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock
from uuid import UUID

from app.storage.models import DocumentRecord, ProcessingJob, utc_now
from app.document_processing.models import DocumentResult
from app.document_processing.tabular_models import TabularResult
from copy import deepcopy
from app.api.schemas import DocumentStatusResponse, SearchDocument


class TemporaryDocumentRepository:
    """Store defensive model copies and exclusively created UUID-named files."""

    def __init__(self, parent_directory: Path | None = None) -> None:
        self._temporary = TemporaryDirectory(prefix="document-api-", dir=parent_directory)
        self.directory = Path(self._temporary.name)
        self._documents: dict[UUID, DocumentRecord] = {}
        self._jobs: dict[UUID, ProcessingJob] = {}
        self._processed: dict[UUID, DocumentResult | TabularResult] = {}
        self._search_content: dict[UUID, tuple[str, ...]] = {}
        self._lock = RLock()
        self._closed = False
        self._active_batches: set[UUID] = set()

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("Repository is closed.")

    @staticmethod
    def _id(value: UUID) -> UUID:
        if not isinstance(value, UUID):
            raise ValueError("Expected a UUID identifier.")
        return value

    def create_document(self, record: DocumentRecord) -> DocumentRecord:
        with self._lock:
            self._ensure_open()
            if record.document_id in self._documents:
                raise ValueError("Document already exists.")
            self._documents[record.document_id] = record.model_copy(deep=True)
            return record.model_copy(deep=True)

    def get_document(self, document_id: UUID) -> DocumentRecord:
        with self._lock:
            self._ensure_open()
            return self._documents[self._id(document_id)].model_copy(deep=True)

    def get_document_status(self, document_id: UUID) -> DocumentStatusResponse:
        """Copy only fields required for frequent status polling."""
        with self._lock:
            self._ensure_open()
            record = self._documents[self._id(document_id)]
            return DocumentStatusResponse(
                document_id=record.document_id, batch_id=record.batch_id,
                filename=record.original_filename, file_type=record.file_type,
                status=record.status, stage=record.current_stage,
                attempt=record.processing_attempt, validation_status=record.validation_status,
                created_at=record.created_at, started_at=record.processing_started_at,
                updated_at=record.updated_at, completed_at=record.processing_completed_at,
                error=record.error.model_copy(deep=True) if record.error else None,
            )

    def search_snapshot(self) -> list[tuple[SearchDocument, tuple[str, ...]]]:
        """Capture search projections atomically, without copying stored DataFrames."""
        with self._lock:
            self._ensure_open()
            snapshots = []
            for record in self._documents.values():
                extraction = record.current_extraction
                terms = [record.original_filename, *self._search_content.get(record.document_id, ())]
                if extraction:
                    for invoice in extraction.invoices:
                        terms.extend(value for value in (
                            invoice.invoice_number, invoice.supplier_name, invoice.customer_name
                        ) if value)
                        terms.extend(item.description for item in invoice.line_items if item.description)
                summary = SearchDocument(
                    document_id=record.document_id, batch_id=record.batch_id,
                    filename=record.original_filename, file_type=record.file_type,
                    file_size=record.file_size_bytes, status=record.status,
                    validation_status=record.validation_status,
                    invoice_count=len(extraction.invoices) if extraction else 0,
                    validation_issue_count=record.validation_result.issue_count if record.validation_result else 0,
                    attempt=record.processing_attempt, created_at=record.created_at,
                    updated_at=record.updated_at,
                )
                snapshots.append((summary, tuple(terms)))
            return snapshots

    def update_document(self, record: DocumentRecord) -> DocumentRecord:
        with self._lock:
            self._ensure_open()
            if record.document_id not in self._documents:
                raise KeyError(record.document_id)
            copy = record.model_copy(deep=True)
            copy.updated_at = utc_now()
            self._documents[copy.document_id] = copy
            return copy.model_copy(deep=True)

    def list_documents(self) -> list[DocumentRecord]:
        with self._lock:
            self._ensure_open()
            return [record.model_copy(deep=True) for record in self._documents.values()]

    def get_batch_documents(self, batch_id: UUID) -> list[DocumentRecord]:
        with self._lock:
            self._ensure_open()
            batch_id = self._id(batch_id)
            return [record.model_copy(deep=True) for record in self._documents.values()
                    if record.batch_id == batch_id]

    def begin_batch_operation(self, batch_id: UUID) -> bool:
        """Reserve a batch without holding the repository lock during work."""
        with self._lock:
            self._ensure_open()
            if batch_id in self._active_batches:
                return False
            self._active_batches.add(batch_id)
            return True

    def end_batch_operation(self, batch_id: UUID) -> None:
        with self._lock:
            self._active_batches.discard(batch_id)

    def publish_documents(self, records: list[DocumentRecord]) -> None:
        """Atomically publish previously prepared document snapshots."""
        copies = [record.model_copy(deep=True) for record in records]
        with self._lock:
            self._ensure_open()
            if any(record.document_id not in self._documents for record in copies):
                raise KeyError("Unknown document.")
            now = utc_now()
            for record in copies:
                record.updated_at = now
            self._documents.update({record.document_id: record for record in copies})

    def remove_job(self, job_id: UUID) -> None:
        with self._lock:
            self._ensure_open()
            self._jobs.pop(self._id(job_id), None)

    def restore_document(self, record: DocumentRecord) -> None:
        """Restore an exact snapshot after failed queue admission."""
        copy = record.model_copy(deep=True)
        with self._lock:
            self._ensure_open()
            if copy.document_id not in self._documents:
                raise KeyError(copy.document_id)
            self._documents[copy.document_id] = copy

    def create_job(self, job: ProcessingJob) -> ProcessingJob:
        with self._lock:
            self._ensure_open()
            if job.job_id in self._jobs:
                raise ValueError("Job already exists.")
            self._jobs[job.job_id] = job.model_copy(deep=True)
            return job.model_copy(deep=True)

    def get_job(self, job_id: UUID) -> ProcessingJob:
        with self._lock:
            self._ensure_open()
            return self._jobs[self._id(job_id)].model_copy(deep=True)

    def update_job(self, job: ProcessingJob) -> ProcessingJob:
        with self._lock:
            self._ensure_open()
            if job.job_id not in self._jobs:
                raise KeyError(job.job_id)
            copy = job.model_copy(deep=True)
            copy.updated_at = utc_now()
            self._jobs[copy.job_id] = copy
            return copy.model_copy(deep=True)

    def store_file(self, document_id: UUID, content: bytes) -> str:
        from hashlib import sha256
        with self._lock:
            self._ensure_open()
            document_id = self._id(document_id)
            if document_id not in self._documents:
                raise KeyError(document_id)
            if not isinstance(content, bytes):
                raise TypeError("Original file content must be bytes.")
            name = str(document_id)
            with (self.directory / name).open("xb") as handle:
                handle.write(content)
            self._documents[document_id].stored_file_reference = name
            self._documents[document_id].content_hash = sha256(content).hexdigest()
            self._documents[document_id].updated_at = utc_now()
            return name

    def read_file(self, document_id: UUID) -> bytes:
        with self._lock:
            self._ensure_open()
            document_id = self._id(document_id)
            if document_id not in self._documents:
                raise KeyError(document_id)
            return (self.directory / str(document_id)).read_bytes()

    def open_upload(self, document_id: UUID):
        """Open a UUID-derived file exclusively after registering its record."""
        with self._lock:
            self._ensure_open()
            document_id = self._id(document_id)
            if document_id not in self._documents:
                raise KeyError(document_id)
            return (self.directory / str(document_id)).open("xb")

    def rollback_upload(self, document_ids: list[UUID], job_id: UUID) -> None:
        """Remove only records and UUID-named files owned by an unscheduled upload."""
        with self._lock:
            self._ensure_open()
            self._jobs.pop(self._id(job_id), None)
            for document_id in document_ids:
                document_id = self._id(document_id)
                (self.directory / str(document_id)).unlink(missing_ok=True)
                self._documents.pop(document_id, None)
                self._processed.pop(document_id, None)
                self._search_content.pop(document_id, None)

    def store_processed(self, document_id: UUID, result: DocumentResult | TabularResult) -> None:
        """Retain an isolated Task 1 result, including tabular DataFrames."""
        copy = deepcopy(result)
        if isinstance(copy, DocumentResult):
            terms = tuple(page.text for page in copy.pages if page.text)
        else:
            terms = tuple(
                str(value) for frame in copy.dataframes.values()
                for row in frame.itertuples(index=False, name=None)
                for value in row if value is not None
            )
        with self._lock:
            self._ensure_open()
            document_id = self._id(document_id)
            if document_id not in self._documents:
                raise KeyError(document_id)
            self._processed[document_id] = copy
            self._search_content[document_id] = terms

    def get_processed(self, document_id: UUID) -> DocumentResult | TabularResult:
        with self._lock:
            self._ensure_open()
            return deepcopy(self._processed[self._id(document_id)])

    def update_batch(self, records: list[DocumentRecord], job: ProcessingJob,
                     processed_updates: dict[UUID, DocumentResult | TabularResult] | None = None) -> None:
        """Publish final document and job snapshots under one repository lock."""
        copies = [record.model_copy(deep=True) for record in records]
        copy_job = job.model_copy(deep=True)
        prepared = {}
        for document_id, result in (processed_updates or {}).items():
            copy = deepcopy(result)
            if isinstance(copy, DocumentResult):
                terms = tuple(page.text for page in copy.pages if page.text)
            else:
                terms = tuple(str(value) for frame in copy.dataframes.values()
                              for row in frame.itertuples(index=False, name=None)
                              for value in row if value is not None)
            prepared[document_id] = (copy, terms)
        with self._lock:
            self._ensure_open()
            if job.job_id not in self._jobs or any(
                record.document_id not in self._documents for record in records
            ):
                raise KeyError("Unknown job or document.")
            now = utc_now()
            for copy in copies:
                copy.updated_at = now
            self._documents.update({copy.document_id: copy for copy in copies})
            for document_id, (result, terms) in prepared.items():
                self._processed[document_id] = result
                self._search_content[document_id] = terms
            copy_job.updated_at = now
            self._jobs[copy_job.job_id] = copy_job

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._temporary.cleanup()
                self._documents.clear()
                self._jobs.clear()
                self._processed.clear()
                self._search_content.clear()
                self._closed = True
