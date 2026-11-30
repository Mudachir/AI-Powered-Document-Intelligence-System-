"""Run existing processing, extraction and batch validation off the event loop."""

from uuid import UUID
import logging

from app.ai_extraction.gemini_client import initialize_gemini_client
from app.ai_extraction.models import InvoiceExtractionResult
from app.ai_extraction.pipeline import extract_document
from app.document_processing.models import ProcessingError, ProcessingStatus
from app.document_processing.router import process_document
from app.storage.models import JobStatus, ProcessingStage, SafeError, utc_now
from app.storage.repository import DocumentRepository
from app.validation.pipeline import validate_documents
from app.config import gemini_api_key

logger = logging.getLogger(__name__)


def _failed_extraction(record, code: str, message: str) -> InvoiceExtractionResult:
    return InvoiceExtractionResult(
        document_id=str(record.document_id), filename=record.original_filename,
        file_type=record.file_type, status=ProcessingStatus.FAILED,
        errors=[ProcessingError(error_code=code, stage="ai_extraction", message=message)],
    )


def process_job(repository: DocumentRepository, job_id: UUID) -> None:
    """Process each document independently, then validate the complete batch."""
    job = repository.get_job(job_id)
    job.status = JobStatus.PROCESSING
    job.started_at = utc_now()
    repository.update_job(job)
    extractions: dict[UUID, InvoiceExtractionResult] = {}
    outcomes: dict[UUID, ProcessingStatus] = {}
    processed_updates = {}
    client = None
    client_failed = False
    for document_id in job.document_ids:
        record = repository.get_document(document_id)
        record.status = JobStatus.PROCESSING
        record.current_stage = ProcessingStage.DOCUMENT_PROCESSING
        if not job.is_reprocessing:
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
            if job.is_reprocessing:
                processed_updates[document_id] = result
            else:
                repository.store_processed(document_id, result)
            outcomes[document_id] = result.status
            record.current_stage = ProcessingStage.AI_EXTRACTION
            repository.update_document(record)
            if result.status == ProcessingStatus.FAILED:
                extraction = _failed_extraction(record, "DOCUMENT_PROCESSING_FAILED", "Document processing failed.")
                extraction.errors = list(result.errors) + extraction.errors
                extraction.warnings = list(result.warnings)
                logger.warning("document_id=%s stage=document_processing code=DOCUMENT_PROCESSING_FAILED", document_id)
            else:
                if client is None and not client_failed:
                    try:
                        client = initialize_gemini_client(api_key=gemini_api_key())
                    except Exception as error:
                        client_failed = True
                        logger.warning("document_id=%s stage=ai_extraction code=GEMINI_UNAVAILABLE exception_type=%s", document_id, type(error).__name__)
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
                if extraction.status != ProcessingStatus.SUCCESS:
                    logger.warning("document_id=%s stage=ai_extraction code=EXTRACTION_INCOMPLETE", document_id)
        except Exception as error:
            extraction_failure = record.current_stage == ProcessingStage.AI_EXTRACTION
            code = "EXTRACTION_ERROR" if extraction_failure else "DOCUMENT_PIPELINE_ERROR"
            message = "Information extraction failed unexpectedly." if extraction_failure else "Document processing failed unexpectedly."
            if not extraction_failure:
                outcomes[document_id] = ProcessingStatus.FAILED
            logger.error("document_id=%s stage=%s code=%s exception_type=%s", document_id, record.current_stage.value, code, type(error).__name__)
            extraction = _failed_extraction(record, code, message)
        extractions[document_id] = extraction
        record = repository.get_document(document_id)
        if not job.is_reprocessing:
            record.original_extraction = extraction.model_copy(deep=True)
            record.current_extraction = extraction.model_copy(deep=True)
            record.result_revision = 1
        record.current_stage = ProcessingStage.FINANCIAL_VALIDATION
        repository.update_document(record)

    validation = None
    try:
        siblings = [record for record in repository.get_batch_documents(job.batch_id)
                    if record.document_id not in extractions] if job.is_reprocessing else []
        validation = validate_documents(
            list(extractions.values()) + [record.current_extraction for record in siblings
                                           if record.current_extraction is not None]
        )
        validations = {UUID(item.document_id): item for item in validation.documents}
        if not set(job.document_ids).issubset(validations):
            raise ValueError("Validation result identifier mismatch.")
    except Exception as error:
        logger.error("job_id=%s stage=financial_validation code=VALIDATION_FAILED exception_type=%s", job_id, type(error).__name__)
        validations = {}

    records = []
    expected_revisions = {}
    for document_id in job.document_ids:
        record = repository.get_document(document_id)
        expected_revisions[document_id] = record.result_revision
        extraction = extractions[document_id]
        if job.is_reprocessing:
            record.original_extraction = extraction.model_copy(deep=True)
            record.current_extraction = extraction.model_copy(deep=True)
            record.result_revision += 1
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
                codes = {error.error_code for error in extraction.errors}
                if "GEMINI_UNAVAILABLE" in codes:
                    record.error = SafeError(code="GEMINI_CONFIGURATION_ERROR", message="Extraction service configuration is unavailable.")
                elif "DOCUMENT_PROCESSING_FAILED" in codes or "DOCUMENT_PIPELINE_ERROR" in codes:
                    record.error = SafeError(code="DOCUMENT_PROCESSING_FAILED", message="Document processing failed.")
                else:
                    record.error = SafeError(code="EXTRACTION_INCOMPLETE", message="Information extraction was unsuccessful or incomplete.")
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
    if job.is_reprocessing:
        for sibling in repository.get_batch_documents(job.batch_id):
            if sibling.document_id in extractions:
                continue
            revised = validations.get(sibling.document_id)
            if revised is not None and revised != sibling.validation_result:
                expected_revisions[sibling.document_id] = sibling.result_revision
                sibling.validation_result = revised
                sibling.validation_status = revised.status
                sibling.result_revision += 1
                records.append(sibling)
            elif not validations and sibling.validation_result is not None:
                expected_revisions[sibling.document_id] = sibling.result_revision
                sibling.validation_result = None
                sibling.validation_status = None
                sibling.result_revision += 1
                records.append(sibling)
    if hasattr(repository, "publish_correction"):
        repository.update_batch(records, job, processed_updates if job.is_reprocessing else None,
                                expected_revisions=expected_revisions)
    elif job.is_reprocessing:
        repository.update_batch(records, job, processed_updates)
    else:
        repository.update_batch(records, job)


def fail_job(repository: DocumentRepository, job_id: UUID) -> None:
    """Finalize any still-active records after an unexpected worker failure."""
    job = repository.get_job(job_id)
    if job.is_reprocessing:
        records = repository.get_batch_documents(job.batch_id)
        expected_revisions = {record.document_id: record.result_revision for record in records}
        target = next(record for record in records if record.document_id in job.document_ids)
        failed = _failed_extraction(target, "JOB_FAILED", "Processing job failed unexpectedly.")
        target.original_extraction = failed.model_copy(deep=True)
        target.current_extraction = failed.model_copy(deep=True)
        target.result_revision += 1
        target.status = JobStatus.FAILED
        target.error = SafeError(code="JOB_FAILED", message="The processing job failed unexpectedly.")
        target.current_stage = None
        target.processing_completed_at = utc_now()
        try:
            result = validate_documents([record.current_extraction for record in records if record.current_extraction is not None])
            validations = {UUID(item.document_id): item for item in result.documents}
        except Exception:
            validations = {}
        for record in records:
            validation = validations.get(record.document_id)
            if record.document_id != target.document_id and record.validation_result != validation:
                record.result_revision += 1
            record.validation_result = validation
            record.validation_status = validation.status if validation else None
        job.status = JobStatus.FAILED
        job.completed_at = utc_now()
        if hasattr(repository, "publish_correction"):
            repository.update_batch(records, job, expected_revisions=expected_revisions)
        else:
            repository.update_batch(records, job)
        return
    records = []
    expected_revisions = {}
    for document_id in job.document_ids:
        record = repository.get_document(document_id)
        expected_revisions[document_id] = record.result_revision
        if record.status in (JobStatus.QUEUED, JobStatus.PROCESSING):
            usable = record.current_extraction and record.current_extraction.invoices
            record.status = JobStatus.PARTIAL_SUCCESS if usable else JobStatus.FAILED
            record.error = SafeError(code="JOB_FAILED", message="The processing job failed unexpectedly.")
            record.current_stage = None
            record.processing_completed_at = utc_now()
        records.append(record)
    job.status = JobStatus.FAILED if all(r.status == JobStatus.FAILED for r in records) else JobStatus.PARTIAL_SUCCESS
    job.completed_at = utc_now()
    if hasattr(repository, "publish_correction"):
        repository.update_batch(records, job, expected_revisions=expected_revisions)
    else:
        repository.update_batch(records, job)
