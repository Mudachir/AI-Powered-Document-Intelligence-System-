"""Preliminary type detection and document processor dispatch."""

import csv
import io
from pathlib import Path
from time import perf_counter
from collections.abc import Mapping
from uuid import uuid4
import zipfile

from app.config import DEFAULT_CONFIG, ProcessingConfig

from .csv_processor import process_csv
from .excel_processor import process_excel
from .image_processor import process_image
from .models import (
    DocumentMetadata,
    DocumentResult,
    ProcessingError,
    ProcessingMetrics,
    ProcessingStatus,
)
from .pdf_processor import process_pdf
from .tabular_models import TabularResult

SUPPORTED_FORMATS = DEFAULT_CONFIG.supported_formats
ProcessingResult = DocumentResult | TabularResult


def _plausible_csv(text: str, config: ProcessingConfig) -> bool:
    """Check CSV structure while allowing irregular and single-column rows.

    Multiple plain-text lines can still resemble a single-column CSV.
    """
    if not text.strip() or any(
        ord(character) < 32 and character not in "\t\r\n"
        for character in text
    ):
        return False

    sample = text[: config.csv_sample_size]
    try:
        delimiter = csv.Sniffer().sniff(
            sample,
            delimiters=config.csv_delimiters,
        ).delimiter
        sniffed = True
    except csv.Error:
        delimiter = (
            "," if "," in config.csv_delimiters
            else config.csv_delimiters[0]
        )
        sniffed = False
        if any(
            candidate in text
            for candidate in ",;\t|"
            if candidate not in config.csv_delimiters
        ):
            return False
        if (
            any(candidate in text for candidate in config.csv_delimiters)
            and not any(
                candidate in sample for candidate in config.csv_delimiters
            )
        ):
            return False

    try:
        rows = csv.reader(
            io.StringIO(text, newline=""),
            delimiter=delimiter,
            strict=True,
        )
        row_count = 0
        nonempty_count = 0
        for row in rows:
            row_count += 1
            if any(field.strip() for field in row):
                nonempty_count += 1
    except csv.Error:
        return False

    return row_count > 0 and (sniffed or nonempty_count >= 2)


def detect_file_type(
    filename: str,
    content: bytes,
    config: ProcessingConfig = DEFAULT_CONFIG,
) -> dict[str, str | None]:
    """Detect a format from its extension and preliminary content.

    Signatures do not prove integrity, and an XLS signature does not prove a
    workbook exists. CSV detection decodes and scans the complete file.
    """
    extension = Path(filename).suffix.lower()

    if not content:
        return {"file_type": None, "status": "failed", "error": "Empty file"}

    expected_type = config.supported_formats.get(extension)
    if expected_type is None:
        return {
            "file_type": None,
            "status": "failed",
            "error": "Unsupported file format",
        }

    detected_type = None

    if content.startswith(b"%PDF-"):
        detected_type = "pdf"
    elif content.startswith(b"\xff\xd8\xff"):
        detected_type = "jpeg"
    elif content.startswith(b"\x89PNG\r\n\x1a\n"):
        detected_type = "png"
    elif content.startswith((b"II\x2a\x00", b"MM\x00\x2a")):
        detected_type = "tiff"
    elif content.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        if expected_type == "xls":
            detected_type = "xls"
    elif content.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                if "xl/workbook.xml" in archive.namelist():
                    detected_type = "xlsx"
        except zipfile.BadZipFile:
            detected_type = None
    elif expected_type == "csv":
        for encoding in config.csv_encodings:
            try:
                text = content.decode(encoding)
                if "\x00" in text:
                    continue
                if _plausible_csv(text, config):
                    detected_type = "csv"
                    break
            except UnicodeError:
                continue

    if detected_type != expected_type:
        return {
            "file_type": detected_type,
            "status": "failed",
            "error": "File format mismatch or unrecognized content",
        }

    return {"file_type": detected_type, "status": "detected", "error": None}


def _failed_document(
    filename: str,
    content: bytes,
    document_id: str,
    file_type: str | None,
    error_code: str,
    message: str,
    stage: str,
    processing_time_seconds: float,
) -> DocumentResult:
    """Represent a rejected or unexpectedly failed document."""
    return DocumentResult(
        document_id=document_id,
        filename=filename,
        file_type=file_type,
        status=ProcessingStatus.FAILED,
        metadata=DocumentMetadata(file_size_bytes=len(content)),
        metrics=ProcessingMetrics(
            processing_time_seconds=processing_time_seconds
        ),
        errors=[
            ProcessingError(
                error_code=error_code,
                stage=stage,
                message=message,
            )
        ],
    )


def process_document(
    filename: str,
    content: bytes,
    config: ProcessingConfig = DEFAULT_CONFIG,
    document_id: str | None = None,
    registry_entry: Mapping[str, str | int | None] | None = None,
) -> ProcessingResult:
    """Route one detected document without repeating registry detection."""
    start_time = perf_counter()
    try:
        detection = (
            registry_entry
            if registry_entry is not None
            else detect_file_type(filename, content, config=config)
        )
    except Exception as error:
        return _failed_document(
            filename,
            content,
            document_id or str(uuid4()),
            None,
            "FILE_DETECTION_FAILED",
            f"File type detection failed: {type(error).__name__}: {error}",
            "file_detection",
            perf_counter() - start_time,
        )
    entry_id = detection.get("document_id")
    resolved_id = document_id or (
        entry_id if isinstance(entry_id, str) and entry_id
        else str(uuid4())
    )
    detected_type = detection.get("file_type")
    file_type = detected_type if isinstance(detected_type, str) else None

    if detection.get("status") != "detected":
        error = detection.get("error")
        return _failed_document(
            filename,
            content,
            resolved_id,
            file_type,
            "FILE_DETECTION_FAILED",
            error if isinstance(error, str) and error
            else "File type detection failed.",
            "file_detection",
            perf_counter() - start_time,
        )

    try:
        if file_type == "pdf":
            return process_pdf(
                filename, content, config=config, document_id=resolved_id
            )
        if file_type in {"jpeg", "png", "tiff"}:
            return process_image(
                filename, content, config=config, document_id=resolved_id
            )
        if file_type in {"xlsx", "xls"}:
            return process_excel(
                filename, content, config=config, document_id=resolved_id
            )
        if file_type == "csv":
            return process_csv(
                filename, content, config=config, document_id=resolved_id
            )
    except Exception as error:
        return _failed_document(
            filename,
            content,
            resolved_id,
            file_type,
            "DOCUMENT_PROCESSING_ERROR",
            f"{type(error).__name__}: {error}",
            "document_routing",
            perf_counter() - start_time,
        )

    return _failed_document(
        filename,
        content,
        resolved_id,
        file_type,
        "UNSUPPORTED_FILE_TYPE",
        "No processor is available for the detected file type.",
        "document_routing",
        perf_counter() - start_time,
    )
