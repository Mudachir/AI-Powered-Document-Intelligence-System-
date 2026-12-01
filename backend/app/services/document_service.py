"""Validate and atomically register an upload batch."""

import asyncio
import json
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException, UploadFile

from app.api.schemas import UploadResponse, UploadedDocument
from app.config import APIConfig, DEFAULT_CONFIG
from app.services.job_queue import JobQueue
from app.storage.models import DocumentRecord, ProcessingJob
from app.storage.temporary import TemporaryDocumentRepository


def _signature_matches(file_type: str, sample: bytes) -> bool:
    signatures = {
        "pdf": (b"%PDF-",),
        "jpeg": (b"\xff\xd8\xff",),
        "png": (b"\x89PNG\r\n\x1a\n",),
        "tiff": (b"II\x2a\x00", b"MM\x00\x2a"),
        "xls": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",),
        "xlsx": (b"PK\x03\x04",),
    }
    if file_type != "csv":
        return sample.startswith(signatures[file_type])
    if sample.startswith((b"%PDF-", b"\xff\xd8\xff", b"\x89PNG", b"PK\x03\x04", b"\xd0\xcf\x11\xe0", b"II\x2a\x00", b"MM\x00\x2a")):
        return False
    if sample.startswith((b"\xff\xfe", b"\xfe\xff")):
        return True
    return b"\x00" not in sample and not any(byte < 32 and byte not in (9, 10, 13) for byte in sample)


async def accept_upload(
    files: list[UploadFile], repository: TemporaryDocumentRepository,
    queue: JobQueue, config: APIConfig, header_sheets_by_index: str | None = None,
) -> UploadResponse:
    """Store one batch and schedule it, or remove every partial artifact."""
    batch_id, job_id = uuid4(), uuid4()
    created = []
    try:
        if not files:
            raise HTTPException(status_code=400)
        if len(files) > config.max_files_per_upload:
            raise HTTPException(status_code=413)
        try:
            headers = json.loads(header_sheets_by_index) if header_sheets_by_index else {}
            if not isinstance(headers, dict) or any(
                not isinstance(key, str) or not key.isascii() or not key.isdigit()
                or str(int(key)) != key or int(key) >= len(files)
                or not isinstance(value, list)
                or any(not isinstance(item, str) or not item.strip() for item in value)
                for key, value in headers.items()
            ):
                raise ValueError("Invalid header configuration")
        except (ValueError, TypeError):
            raise HTTPException(status_code=400) from None
        async with queue.admission_lock:
            if not queue.accepting or queue.queue.full():
                raise HTTPException(status_code=503)
            total = 0
            try:
                for index, file in enumerate(files):
                    filename = file.filename or ""
                    extension = Path(filename).suffix.lower()
                    file_type = DEFAULT_CONFIG.supported_formats.get(extension)
                    if not filename:
                        raise HTTPException(status_code=400)
                    if file_type is None:
                        raise HTTPException(status_code=415)
                    record = DocumentRecord(
                        batch_id=batch_id, original_filename=filename,
                        file_type=file_type, file_size_bytes=0,
                        header_sheets=headers.get(str(index), []),
                    )
                    repository.create_document(record)
                    created.append(record.document_id)
                    size = 0
                    digest = sha256()
                    sample = b""
                    with repository.open_upload(record.document_id) as handle:
                        while True:
                            chunk = await file.read(64 * 1024)
                            if not chunk:
                                break
                            digest.update(chunk)
                            size += len(chunk)
                            total += len(chunk)
                            if size > config.max_file_size or total > config.max_total_upload_size:
                                raise HTTPException(status_code=413)
                            if len(sample) < 8192:
                                sample += chunk[:8192 - len(sample)]
                            handle.write(chunk)
                    if not size:
                        raise HTTPException(status_code=400)
                    if not _signature_matches(file_type, sample):
                        raise HTTPException(status_code=415)
                    record.file_size_bytes = size
                    record.content_hash = digest.hexdigest()
                    record.stored_file_reference = str(record.document_id)
                    repository.update_document(record)
                job = ProcessingJob(job_id=job_id, batch_id=batch_id, document_ids=created)
                repository.create_job(job)
                try:
                    queue.schedule(job_id)
                except (asyncio.QueueFull, RuntimeError, ValueError):
                    raise HTTPException(status_code=503) from None
            except BaseException:
                repository.rollback_upload(created, job_id)
                raise
        return UploadResponse(
            batch_id=batch_id, job_id=job_id, total_documents=len(created),
            documents=[UploadedDocument(document_id=doc_id, filename=file.filename)
                       for doc_id, file in zip(created, files)],
        )
    finally:
        for file in files:
            await file.close()
