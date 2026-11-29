"""Register and process document batches sequentially."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from time import perf_counter
import uuid

from app.config import DEFAULT_CONFIG, ProcessingConfig

from .models import ProcessingStatus
from .router import (
    ProcessingResult,
    _failed_document,
    detect_file_type,
    process_document,
)


def build_document_registry(
    uploaded_files: Mapping[str, bytes],
    config: ProcessingConfig = DEFAULT_CONFIG,
) -> list[dict[str, str | int | None]]:
    """Register each file independently with preliminary detection results."""
    document_registry: list[dict[str, str | int | None]] = []

    for filename, content in uploaded_files.items():
        try:
            detection = detect_file_type(filename, content, config=config)
        except Exception as error:
            detection = {
                "file_type": None,
                "status": "failed",
                "error": (
                    "File type detection failed: "
                    f"{type(error).__name__}: {error}"
                ),
            }
        document_info = {
            "document_id": str(uuid.uuid4()),
            "filename": filename,
            "extension": Path(filename).suffix.lower(),
            "file_type": detection["file_type"],
            "file_size_bytes": len(content),
            "status": detection["status"],
            "error": detection["error"],
        }
        document_registry.append(document_info)

    return document_registry


@dataclass
class UnifiedBatchResult:
    """In-memory batch outcome that can retain tabular DataFrames."""

    batch_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    documents: list[ProcessingResult] = field(default_factory=list)
    processing_time_seconds: float = 0.0

    @property
    def total_documents(self) -> int:
        return len(self.documents)

    @property
    def successful_documents(self) -> int:
        return sum(
            document.status == ProcessingStatus.SUCCESS
            for document in self.documents
        )

    @property
    def partially_successful_documents(self) -> int:
        return sum(
            document.status == ProcessingStatus.PARTIAL_SUCCESS
            for document in self.documents
        )

    @property
    def failed_documents(self) -> int:
        return sum(
            document.status == ProcessingStatus.FAILED
            for document in self.documents
        )


def process_batch(
    uploaded_files: Mapping[str, bytes],
    config: ProcessingConfig = DEFAULT_CONFIG,
) -> UnifiedBatchResult:
    """Detect once, then process each document independently in input order."""
    start_time = perf_counter()
    registry = build_document_registry(uploaded_files, config=config)
    documents: list[ProcessingResult] = []

    for entry in registry:
        filename = str(entry["filename"])
        content = uploaded_files[filename]
        document_id = str(entry["document_id"])
        document_start = perf_counter()
        try:
            result = process_document(
                filename,
                content,
                config=config,
                document_id=document_id,
                registry_entry=entry,
            )
        except Exception as error:
            detected_type = entry["file_type"]
            result = _failed_document(
                filename,
                content,
                document_id,
                detected_type if isinstance(detected_type, str) else None,
                "BATCH_DOCUMENT_ERROR",
                f"{type(error).__name__}: {error}",
                "batch_processing",
                perf_counter() - document_start,
            )
        documents.append(result)

    return UnifiedBatchResult(
        documents=documents,
        processing_time_seconds=perf_counter() - start_time,
    )
