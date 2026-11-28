"""Build document metadata from in-memory uploaded file contents."""

from collections.abc import Mapping
from pathlib import Path
import uuid

from .router import detect_file_type


def build_document_registry(
    uploaded_files: Mapping[str, bytes],
) -> list[dict[str, str | int | None]]:
    """Register each file independently with preliminary detection results."""
    document_registry: list[dict[str, str | int | None]] = []

    for filename, content in uploaded_files.items():
        detection = detect_file_type(filename, content)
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
