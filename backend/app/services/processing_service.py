"""Run existing processing, extraction and batch validation off the event loop."""

from uuid import UUID

from app.ai_extraction.gemini_client import initialize_gemini_client
from app.ai_extraction.models import InvoiceExtractionResult
from app.ai_extraction.pipeline import extract_document
from app.document_processing.models import ProcessingError, ProcessingStatus
from app.document_processing.router import process_document
from app.storage.models import JobStatus, ProcessingStage, SafeError, utc_now
from app.storage.temporary import TemporaryDocumentRepository
from app.validation.pipeline import validate_documents


def _failed_extraction(record, code: str, message: str) -> InvoiceExtractionResult:
    return InvoiceExtractionResult(
        document_id=str(record.document_id), filename=record.original_filename,
        file_type=record.file_type, status=ProcessingStatus.FAILED,
        errors=[ProcessingError(error_code=code, stage="ai_extraction", message=message)],
    )


def process_job(repository: TemporaryDocumentRepository, job_id: UUID) -> None:
    """Process each document independently, then validate the complete batch."""
    job = repository.get_job(job_id)
    job.status = JobStatus.PROCESSING
    job.started_at = utc_now()
    repository.update_job(job)
    extractions: dict[UUID, InvoiceExtractionResult] = {}
    outcomes: dict[UUID, ProcessingStatus] = {}
    client = None
    client_failed = False
    for document_id in job.document_ids:
        record = repository.get_document(document_id)
        record.status = JobStatus.PROCESSING
        record.current_stage = ProcessingStage.DOCUMENT_PROCESSING
        record.processing_attempt += 1
        record.processing_started_at = utc_now()
        repository.update_document(record)
        try:
            result = process_document(
                record.original_filename, repository.read_file(document_id),
                document_id=str(document_id),
            )
            if result.document_id != str(document_id):
                raise ValueError("Processing result identifier mismatch.")
            repository.store_processed(document_id, result)
            outcomes[document_id] = result.status
            record.current_stage = ProcessingStage.AI_EXTRACTION
            repository.update_document(record)
            if result.status == ProcessingStatus.FAILED:
                extraction = _failed_extraction(record, "DOCUMENT_PROCESSING_FAILED", "Document processing failed.")
                extraction.errors = list(result.errors) + extraction.errors
                extraction.warnings = list(result.warnings)
            else:
                if client is None and not client_failed:
                    try:
                        client = initialize_gemini_client()
                    except Exception:
                        client_failed = True
                if client is None:
                    extraction = _failed_extraction(record, "GEMINI_UNAVAILABLE", "Extraction service is unavailable.")
                    extraction.errors = list(result.errors) + extraction.errors
                    extraction.warnings = list(result.warnings)
                else:
                    extraction = extract_document(
                        result, client, header_sheets=set(record.header_sheets)
                    )
                if extraction.document_id != str(document_id):
                    raise ValueError("Extraction result identifier mismatch.")
        except Exception:
            outcomes[document_id] = ProcessingStatus.FAILED
            extraction = _failed_extraction(record, "DOCUMENT_PIPELINE_ERROR", "Document processing failed unexpectedly.")
        extractions[document_id] = extraction
        record = repository.get_document(document_id)
        record.original_extraction = extraction.model_copy(deep=True)
        record.current_extraction = extraction.model_copy(deep=True)
        record.result_revision = 1
        record.current_stage = ProcessingStage.FINANCIAL_VALIDATION
        repository.update_document(record)

    validation = None
    try:
        validation = validate_documents(list(extractions.values()))
        validations = {UUID(item.document_id): item for item in validation.documents}
        if set(validations) != set(job.document_ids):
            raise ValueError("Validation result identifier mismatch.")
    except Exception:
        validations = {}

    records = []
    for document_id in job.document_ids:
        record = repository.get_document(document_id)
        extraction = extractions[document_id]
        result = validations.get(document_id)
        usable = bool(extraction.invoices)
        if result is None:
            record.status = JobStatus.PARTIAL_SUCCESS if usable else JobStatus.FAILED
            record.error = SafeError(code="VALIDATION_FAILED", message="Financial validation failed.")
        else:
            record.validation_result = result
            record.validation_status = result.status
            if extraction.status == ProcessingStatus.FAILED:
                record.status = JobStatus.PARTIAL_SUCCESS if usable else JobStatus.FAILED
            elif extraction.status == ProcessingStatus.PARTIAL_SUCCESS or outcomes[document_id] == ProcessingStatus.PARTIAL_SUCCESS:
                record.status = JobStatus.PARTIAL_SUCCESS if usable else JobStatus.FAILED
            else:
                record.status = JobStatus.COMPLETED
            if record.status != JobStatus.COMPLETED:
                record.error = SafeError(code="PROCESSING_INCOMPLETE", message="Document processing or extraction was incomplete.")
        record.processing_completed_at = utc_now()
        record.current_stage = None
        records.append(record)
    statuses = [record.status for record in records]
    job.status = (
        JobStatus.COMPLETED if all(status == JobStatus.COMPLETED for status in statuses)
        else JobStatus.FAILED if all(status == JobStatus.FAILED for status in statuses)
        else JobStatus.PARTIAL_SUCCESS
    )
    job.completed_at = utc_now()
    repository.update_batch(records, job)


def fail_job(repository: TemporaryDocumentRepository, job_id: UUID) -> None:
    """Finalize any still-active records after an unexpected worker failure."""
    job = repository.get_job(job_id)
    records = []
    for document_id in job.document_ids:
        record = repository.get_document(document_id)
        if record.status in (JobStatus.QUEUED, JobStatus.PROCESSING):
            usable = record.current_extraction and record.current_extraction.invoices
            record.status = JobStatus.PARTIAL_SUCCESS if usable else JobStatus.FAILED
            record.error = SafeError(code="JOB_FAILED", message="The processing job failed unexpectedly.")
            record.current_stage = None
            record.processing_completed_at = utc_now()
        records.append(record)
    job.status = JobStatus.FAILED if all(r.status == JobStatus.FAILED for r in records) else JobStatus.PARTIAL_SUCCESS
    job.completed_at = utc_now()
    repository.update_batch(records, job)
