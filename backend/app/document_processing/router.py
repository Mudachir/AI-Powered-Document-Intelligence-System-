"""Preliminary file type detection without full document integrity checks."""

import csv
import io
from pathlib import Path
import zipfile

from app.config import DEFAULT_CONFIG, ProcessingConfig


SUPPORTED_FORMATS = DEFAULT_CONFIG.supported_formats


def detect_file_type(
    filename: str,
    content: bytes,
    config: ProcessingConfig = DEFAULT_CONFIG,
) -> dict[str, str | None]:
    """Detect a format from its extension and preliminary content.

    Signatures do not prove integrity, and an XLS signature does not prove a
    workbook exists. CSV sniffing decodes the full file and may reject valid
    single-column CSV content.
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
                if "\x00" in text or not text.strip():
                    continue
                csv.Sniffer().sniff(
                    text[: config.csv_sample_size],
                    delimiters=config.csv_delimiters,
                )
                detected_type = "csv"
                break
            except (UnicodeError, csv.Error):
                continue

    if detected_type != expected_type:
        return {
            "file_type": detected_type,
            "status": "failed",
            "error": "File format mismatch or unrecognized content",
        }

    return {"file_type": detected_type, "status": "detected", "error": None}
