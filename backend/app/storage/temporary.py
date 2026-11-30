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


class TemporaryDocumentRepository:
    """Store defensive model copies and exclusively created UUID-named files."""

    def __init__(self, parent_directory: Path | None = None) -> None:
        self._temporary = TemporaryDirectory(prefix="document-api-", dir=parent_directory)
        self.directory = Path(self._temporary.name)
        self._documents: dict[UUID, DocumentRecord] = {}
        self._jobs: dict[UUID, ProcessingJob] = {}
        self._processed: dict[UUID, DocumentResult | TabularResult] = {}
        self._lock = RLock()
        self._closed = False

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

    def store_processed(self, document_id: UUID, result: DocumentResult | TabularResult) -> None:
        """Retain an isolated Task 1 result, including tabular DataFrames."""
        with self._lock:
            self._ensure_open()
            document_id = self._id(document_id)
            if document_id not in self._documents:
                raise KeyError(document_id)
            self._processed[document_id] = deepcopy(result)

    def get_processed(self, document_id: UUID) -> DocumentResult | TabularResult:
        with self._lock:
            self._ensure_open()
            return deepcopy(self._processed[self._id(document_id)])

    def update_batch(self, records: list[DocumentRecord], job: ProcessingJob) -> None:
        """Publish final document and job snapshots under one repository lock."""
        with self._lock:
            self._ensure_open()
            if job.job_id not in self._jobs or any(
                record.document_id not in self._documents for record in records
            ):
                raise KeyError("Unknown job or document.")
            now = utc_now()
            for record in records:
                copy = record.model_copy(deep=True)
                copy.updated_at = now
                self._documents[copy.document_id] = copy
            copy_job = job.model_copy(deep=True)
            copy_job.updated_at = now
            self._jobs[copy_job.job_id] = copy_job

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._temporary.cleanup()
                self._documents.clear()
                self._jobs.clear()
                self._processed.clear()
                self._closed = True
