"""Test preliminary format detection, not full document integrity."""

from io import BytesIO
from pathlib import Path
import operator
import zipfile
from unittest.mock import patch

import pandas as pd
import pytest

from app.config import DEFAULT_CONFIG, ProcessingConfig
from app.document_processing.models import (
    DocumentMetadata,
    DocumentResult,
    ProcessingStatus,
)
from app.document_processing.pipeline import build_document_registry
from app.document_processing.router import (
    SUPPORTED_FORMATS,
    detect_file_type,
    process_document,
)
from app.document_processing.tabular_models import TabularResult


def test_pdf_signature_detection() -> None:
    # A header alone is sufficient for preliminary detection.
    assert detect_file_type("report.pdf", b"%PDF-1.7") == {
        "file_type": "pdf",
        "status": "detected",
        "error": None,
    }


def test_jpeg_signature_detection() -> None:
    assert detect_file_type("photo.jpg", b"\xff\xd8\xff")["status"] == "detected"


def test_png_signature_detection() -> None:
    result = detect_file_type("image.png", b"\x89PNG\r\n\x1a\n")
    assert result["file_type"] == "png"
    assert result["status"] == "detected"


def test_tiff_signature_detection() -> None:
    result = detect_file_type("scan.tif", b"II\x2a\x00")
    assert result["file_type"] == "tiff"
    assert result["status"] == "detected"


def test_csv_detection() -> None:
    result = detect_file_type("rows.csv", b"name,amount\nA,1\nB,2\n")
    assert result == {"file_type": "csv", "status": "detected", "error": None}


def test_empty_file_rejection() -> None:
    assert detect_file_type("empty.pdf", b"") == {
        "file_type": None,
        "status": "failed",
        "error": "Empty file",
    }


def test_unsupported_format_rejection() -> None:
    assert detect_file_type("notes.txt", b"some text") == {
        "file_type": None,
        "status": "failed",
        "error": "Unsupported file format",
    }


def test_extension_content_mismatch_rejection() -> None:
    assert detect_file_type("wrong.jpg", b"%PDF-1.7") == {
        "file_type": "pdf",
        "status": "failed",
        "error": "File format mismatch or unrecognized content",
    }


def test_supported_format_extensions() -> None:
    assert set(SUPPORTED_FORMATS) == {
        ".pdf", ".jpg", ".jpeg", ".png", ".tif", ".tiff",
        ".xlsx", ".xls", ".csv",
    }


def test_uppercase_extension() -> None:
    assert detect_file_type("REPORT.PDF", b"%PDF-1.7")["status"] == "detected"


@pytest.mark.parametrize("extension", [".jpg", ".jpeg", ".JPG", ".JPEG"])
def test_jpeg_extension_aliases(extension: str) -> None:
    result = detect_file_type(f"photo{extension}", b"\xff\xd8\xff")
    assert result["file_type"] == "jpeg"
    assert result["status"] == "detected"


@pytest.mark.parametrize(
    ("extension", "signature"),
    [(".tif", b"II\x2a\x00"), (".tiff", b"MM\x00\x2a")],
)
def test_both_tiff_byte_orders(extension: str, signature: bytes) -> None:
    result = detect_file_type(f"scan{extension}", signature)
    assert result["file_type"] == "tiff"
    assert result["status"] == "detected"


def test_xls_container_signature() -> None:
    signature = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
    assert detect_file_type("legacy.xls", signature) == {
        "file_type": "xls",
        "status": "detected",
        "error": None,
    }


def test_xlsx_zip_with_workbook_structure(tmp_path: Path) -> None:
    archive_path = tmp_path / "synthetic.xlsx"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("xl/workbook.xml", "<workbook/>")

    result = detect_file_type("synthetic.xlsx", archive_path.read_bytes())
    assert result == {"file_type": "xlsx", "status": "detected", "error": None}


def test_invalid_zip_content() -> None:
    result = detect_file_type("broken.xlsx", b"PK\x03\x04broken")
    assert result == {
        "file_type": None,
        "status": "failed",
        "error": "File format mismatch or unrecognized content",
    }


def test_zip_without_workbook_structure(tmp_path: Path) -> None:
    archive_path = tmp_path / "other.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("other.txt", "content")

    result = detect_file_type("not_a_workbook.xlsx", archive_path.read_bytes())
    assert result["file_type"] is None
    assert result["status"] == "failed"


def test_semicolon_delimited_csv() -> None:
    result = detect_file_type("rows.csv", b"name;amount\nA;1\nB;2\n")
    assert result["status"] == "detected"


def test_utf8_bom_csv() -> None:
    result = detect_file_type("rows.csv", b"\xef\xbb\xbfname,amount\nA,1\nB,2\n")
    assert result["status"] == "detected"


def test_utf16_csv() -> None:
    content = "name,amount\nA,1\nB,2\n".encode("utf-16")
    assert detect_file_type("rows.csv", content)["status"] == "detected"


def test_cp1252_csv() -> None:
    content = "name,city\nAndré,Montréal\n".encode("cp1252")
    assert detect_file_type("rows.csv", content)["status"] == "detected"


def test_default_configuration_preserves_detection() -> None:
    content = b"%PDF-1.7"

    assert detect_file_type("report.pdf", content) == detect_file_type(
        "report.pdf", content, config=DEFAULT_CONFIG
    )
    assert SUPPORTED_FORMATS is DEFAULT_CONFIG.supported_formats


def test_custom_supported_formats() -> None:
    custom_config = ProcessingConfig(supported_formats={".dat": "pdf"})

    assert detect_file_type(
        "report.dat", b"%PDF-1.7", config=custom_config
    )["status"] == "detected"
    assert detect_file_type("report.dat", b"%PDF-1.7")["status"] == "failed"
    assert detect_file_type(
        "report.pdf", b"%PDF-1.7", config=custom_config
    )["error"] == "Unsupported file format"


def test_custom_csv_encodings() -> None:
    content = "name,amount\nA,1\nB,2\n".encode("utf-16")
    utf16_config = ProcessingConfig(csv_encodings=("utf-16",))
    utf8_config = ProcessingConfig(csv_encodings=("utf-8-sig",))

    assert detect_file_type(
        "rows.csv", content, config=utf16_config
    )["status"] == "detected"
    assert detect_file_type(
        "rows.csv", content, config=utf8_config
    )["status"] == "failed"


def test_custom_csv_delimiters() -> None:
    content = b"name;amount\nA;1\nB;2\n"
    semicolon_config = ProcessingConfig(csv_delimiters=";")
    comma_config = ProcessingConfig(csv_delimiters=",")

    assert detect_file_type(
        "rows.csv", content, config=semicolon_config
    )["status"] == "detected"
    assert detect_file_type(
        "rows.csv", content, config=comma_config
    )["status"] == "failed"


def test_custom_csv_sample_size() -> None:
    content = b"name,amount\nA,1\nB,2\n"
    short_sample_config = ProcessingConfig(csv_sample_size=3)

    assert detect_file_type("rows.csv", content)["status"] == "detected"
    assert detect_file_type(
        "rows.csv", content, config=short_sample_config
    )["status"] == "failed"


def test_existing_supported_formats_remains_readonly() -> None:
    with pytest.raises(TypeError):
        operator.setitem(SUPPORTED_FORMATS, ".txt", "txt")


def test_custom_configuration_does_not_modify_default() -> None:
    custom_config = ProcessingConfig(
        supported_formats={".dat": "pdf"},
        csv_encodings=("utf-16",),
        csv_delimiters=";",
        csv_sample_size=3,
    )

    assert custom_config.supported_formats != DEFAULT_CONFIG.supported_formats
    assert ".dat" not in DEFAULT_CONFIG.supported_formats
    assert DEFAULT_CONFIG.csv_encodings == ("utf-8-sig", "utf-16", "cp1252")
    assert DEFAULT_CONFIG.csv_delimiters == ",;\t|"
    assert DEFAULT_CONFIG.csv_sample_size == 8192


def _sample_content(filename: str) -> bytes:
    suffix = Path(filename).suffix.lower()
    if suffix == ".pdf":
        return b"%PDF-1.7"
    if suffix in {".jpg", ".jpeg"}:
        return b"\xff\xd8\xff"
    if suffix == ".png":
        return b"\x89PNG\r\n\x1a\n"
    if suffix in {".tif", ".tiff"}:
        return b"II\x2a\x00"
    if suffix == ".xls":
        return b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
    if suffix == ".xlsx":
        with BytesIO() as buffer:
            with zipfile.ZipFile(buffer, "w") as archive:
                archive.writestr("xl/workbook.xml", "<workbook/>")
            return buffer.getvalue()
    return b"ID,Amount\n0001,10\n"


@pytest.mark.parametrize(
    ("filename", "processor_name", "tabular"),
    [
        ("a.pdf", "process_pdf", False),
        ("a.jpg", "process_image", False),
        ("a.jpeg", "process_image", False),
        ("a.png", "process_image", False),
        ("a.tif", "process_image", False),
        ("a.tiff", "process_image", False),
        ("a.xlsx", "process_excel", True),
        ("a.xls", "process_excel", True),
        ("a.csv", "process_csv", True),
    ],
)
def test_process_document_routes_supported_formats(
    filename: str, processor_name: str, tabular: bool
) -> None:
    content = _sample_content(filename)
    if tabular:
        expected = TabularResult(
            document_id="routed-id",
            filename=filename,
            file_type=DEFAULT_CONFIG.supported_formats[Path(filename).suffix.lower()],
            status=ProcessingStatus.SUCCESS,
            metadata=DocumentMetadata(file_size_bytes=len(content)),
        )
    else:
        expected = DocumentResult(
            document_id="routed-id",
            filename=filename,
            status=ProcessingStatus.SUCCESS,
            metadata=DocumentMetadata(file_size_bytes=len(content)),
        )
    with patch(
        f"app.document_processing.router.{processor_name}",
        return_value=expected,
    ) as processor:
        result = process_document(
            filename, content, document_id="routed-id"
        )
    assert result is expected
    processor.assert_called_once_with(
        filename, content, config=DEFAULT_CONFIG, document_id="routed-id"
    )


def test_validated_registry_entry_avoids_second_detection() -> None:
    content = b"%PDF-1.7"
    entry = build_document_registry({"invoice.pdf": content})[0]
    expected = DocumentResult(
        document_id=str(entry["document_id"]),
        filename="invoice.pdf",
        status=ProcessingStatus.SUCCESS,
        metadata=DocumentMetadata(file_size_bytes=len(content)),
    )
    with (
        patch(
            "app.document_processing.router.detect_file_type"
        ) as detection,
        patch(
            "app.document_processing.router.process_pdf",
            return_value=expected,
        ) as processor,
    ):
        result = process_document(
            "invoice.pdf", content, registry_entry=entry
        )
    detection.assert_not_called()
    assert result.document_id == entry["document_id"]
    processor.assert_called_once()


@pytest.mark.parametrize(
    ("filename", "content"),
    [
        ("empty.pdf", b""),
        ("unknown.txt", b"notes"),
        ("wrong.jpg", b"%PDF-1.7"),
    ],
)
def test_process_document_retains_detection_failures(
    filename: str, content: bytes
) -> None:
    result = process_document(
        filename, content, document_id="failed-document-id"
    )
    assert isinstance(result, DocumentResult)
    assert result.document_id == "failed-document-id"
    assert result.status == ProcessingStatus.FAILED
    assert result.metadata.file_size_bytes == len(content)
    assert result.errors[0].error_code == "FILE_DETECTION_FAILED"


def test_process_document_handles_unexpected_detection_exception() -> None:
    content = b"%PDF-1.7"
    with (
        patch(
            "app.document_processing.router.detect_file_type",
            side_effect=RuntimeError("unexpected detector failure"),
        ),
        patch("app.document_processing.router.process_pdf") as processor,
    ):
        result = process_document(
            "invoice.pdf", content, document_id="known-document-id"
        )
    assert isinstance(result, DocumentResult)
    assert result.document_id == "known-document-id"
    assert result.filename == "invoice.pdf"
    assert result.metadata.file_size_bytes == len(content)
    assert result.status == ProcessingStatus.FAILED
    assert result.errors[0].error_code == "FILE_DETECTION_FAILED"
    assert result.errors[0].stage == "file_detection"
    assert "RuntimeError: unexpected detector failure" in result.errors[0].message
    processor.assert_not_called()


def test_process_document_handles_processor_exception() -> None:
    with patch(
        "app.document_processing.router.process_pdf",
        side_effect=RuntimeError("processor failed"),
    ):
        result = process_document(
            "invoice.pdf", b"%PDF-1.7", document_id="error-id"
        )
    assert isinstance(result, DocumentResult)
    assert result.document_id == "error-id"
    assert result.status == ProcessingStatus.FAILED
    assert result.errors[0].error_code == "DOCUMENT_PROCESSING_ERROR"
    assert "RuntimeError" in result.errors[0].message


def test_process_document_rejects_unroutable_detected_type() -> None:
    entry = {
        "document_id": "unknown-id",
        "filename": "mystery.bin",
        "file_type": "mystery",
        "status": "detected",
        "error": None,
    }
    result = process_document(
        "mystery.bin", b"data", registry_entry=entry
    )
    assert isinstance(result, DocumentResult)
    assert result.status == ProcessingStatus.FAILED
    assert result.errors[0].error_code == "UNSUPPORTED_FILE_TYPE"


@pytest.mark.parametrize(
    "content",
    [
        b"ID\n0001\n0002\n",
        (
            b'INVOICE\nInvoice Number,000123\n\n'
            b'Product,Quantity,Price\n"Mouse, wireless",2,50\n'
        ),
    ],
)
def test_csv_detector_accepts_single_column_and_irregular_rows(
    content: bytes
) -> None:
    assert detect_file_type("records.csv", content)["status"] == "detected"
    result = process_document("records.csv", content)
    assert isinstance(result, TabularResult)
    assert result.status == ProcessingStatus.SUCCESS
    assert isinstance(result.dataframes["records"], pd.DataFrame)


@pytest.mark.parametrize(
    "content",
    [
        b"This is just a sentence.",
        b"\x01\x02\x03\n\x04\x05",
        b'Product,Price\n"unclosed,100',
    ],
)
def test_csv_detector_rejects_non_csv_content(content: bytes) -> None:
    assert detect_file_type("records.csv", content)["status"] == "failed"
    result = process_document("records.csv", content)
    assert isinstance(result, DocumentResult)
    assert result.status == ProcessingStatus.FAILED
