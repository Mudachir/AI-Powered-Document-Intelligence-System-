"""Test preliminary format detection, not full document integrity."""

from pathlib import Path
import operator
import zipfile

import pytest

from app.config import DEFAULT_CONFIG, ProcessingConfig
from app.document_processing.router import SUPPORTED_FORMATS, detect_file_type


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
