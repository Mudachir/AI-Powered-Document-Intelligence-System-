"""Application-scoped bounded queue with graceful thread-aware shutdown."""

import asyncio
import logging
from uuid import UUID

from app.services.processing_service import fail_job, process_job
from app.storage.repository import DocumentRepository

logger = logging.getLogger(__name__)


class JobQueue:
    """Sequential jobs run in threads; shutdown waits for queued and active jobs."""

    def __init__(self, repository: DocumentRepository, capacity: int, workers: int, indexer=None):
        self.repository = repository
        self.indexer = indexer
        self.queue: asyncio.Queue[UUID | None] = asyncio.Queue(maxsize=capacity)
        self.admission_lock = asyncio.Lock()
        self.scheduled: set[UUID] = set()
        self.accepting = True
        self.workers = [asyncio.create_task(self._worker()) for _ in range(workers)]

    def schedule(self, job_id: UUID) -> None:
        """Schedule once while the caller holds the admission lock."""
        if not self.accepting:
            raise RuntimeError("Queue is shutting down.")
        if job_id in self.scheduled:
            raise ValueError("Job already scheduled.")
        self.queue.put_nowait(job_id)
        self.scheduled.add(job_id)

    async def _worker(self) -> None:
        while True:
            job_id = await self.queue.get()
            try:
                if job_id is None:
                    return
                try:
                    await asyncio.to_thread(process_job, self.repository, job_id)
                except Exception as error:
                    logger.error("job_id=%s code=JOB_FAILED exception_type=%s", job_id, type(error).__name__)
                    try:
                        await asyncio.to_thread(fail_job, self.repository, job_id)
                    except Exception as finalization_error:
                        logger.error("job_id=%s code=JOB_FINALIZATION_FAILED exception_type=%s", job_id, type(finalization_error).__name__)
            finally:
                if job_id is not None:
                    if self.indexer:
                        self.indexer.request()
                    try:
                        job = self.repository.get_job(job_id)
                        if job.is_reprocessing:
                            self.repository.end_batch_operation(job.batch_id)
                    except Exception as error:
                        logger.error("job_id=%s code=BATCH_RELEASE_FAILED exception_type=%s", job_id, type(error).__name__)
                self.queue.task_done()

    async def close(self) -> None:
        """Stop admissions and drain work before storage cleanup; may wait for OCR/API."""
        async with self.admission_lock:
            self.accepting = False
        await self.queue.join()
        for _ in self.workers:
            await self.queue.put(None)
        await asyncio.gather(*self.workers)
