"""Admit explicit reprocessing jobs without losing prior results."""

import asyncio
from uuid import UUID

from fastapi import HTTPException

from app.api.schemas import ReprocessResponse
from app.storage.models import JobStatus, ProcessingJob
from app.api.errors import OperationError


async def reprocess_document(repo, queue, document_id: UUID) -> ReprocessResponse:
    """Reserve the original batch and enqueue exactly one new attempt."""
    try:
        original = repo.get_document(document_id)
    except KeyError:
        raise HTTPException(404) from None
    if not repo.begin_batch_operation(original.batch_id):
        raise OperationError(409, "BATCH_BUSY", "Another batch operation is in progress.") from None
    scheduled = False
    job = None
    try:
        async with queue.admission_lock:
            if not queue.accepting or queue.queue.full():
                raise OperationError(503, "QUEUE_UNAVAILABLE", "Processing queue is unavailable.")
            original = repo.get_document(document_id)
            siblings = repo.get_batch_documents(original.batch_id)
            if any(record.status in (JobStatus.QUEUED, JobStatus.PROCESSING) for record in siblings):
                raise OperationError(409, "BATCH_BUSY", "Another batch operation is in progress.")
            if original.status not in (JobStatus.FAILED, JobStatus.PARTIAL_SUCCESS):
                raise OperationError(409, "REPROCESS_UNAVAILABLE", "Document cannot be reprocessed in its current state.")
            if original.correction_history:
                raise OperationError(409, "CORRECTIONS_EXIST", "Document contains manual corrections.")
            try:
                repo.read_file(document_id)
            except (FileNotFoundError, KeyError):
                raise OperationError(409, "ORIGINAL_UNAVAILABLE", "Original document is unavailable.") from None
            updated = original.model_copy(deep=True)
            updated.attempt_history.append({
                "attempt": original.processing_attempt, "status": original.status.value,
                "original_extraction": original.original_extraction.model_dump(mode="json") if original.original_extraction else None,
                "current_extraction": original.current_extraction.model_dump(mode="json") if original.current_extraction else None,
                "validation_result": original.validation_result.model_dump(mode="json") if original.validation_result else None,
                "revision": original.result_revision,
            })
            updated.processing_attempt += 1
            updated.status = JobStatus.QUEUED
            updated.current_stage = None
            updated.error = None
            job = ProcessingJob(batch_id=original.batch_id, document_ids=[document_id], is_reprocessing=True)
            try:
                if hasattr(repo, "admit_reprocessing"):
                    repo.admit_reprocessing(job, updated)
                else:
                    repo.create_job(job)
                    repo.update_document(updated)
                queue.schedule(job.job_id)
            except (asyncio.QueueFull, RuntimeError, ValueError):
                repo.restore_document(original)
                repo.remove_job(job.job_id)
                raise OperationError(503, "QUEUE_UNAVAILABLE", "Processing queue is unavailable.") from None
            except Exception:
                repo.restore_document(original)
                repo.remove_job(job.job_id)
                raise
            scheduled = True
        return ReprocessResponse(document_id=document_id, batch_id=original.batch_id,
                                 job_id=job.job_id, status=JobStatus.QUEUED,
                                 attempt=updated.processing_attempt)
    finally:
        if not scheduled:
            repo.end_batch_operation(original.batch_id)
