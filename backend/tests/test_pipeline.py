"""Test independent document registry creation with synthetic file bytes."""

import uuid

from app.config import ProcessingConfig
from app.document_processing.pipeline import build_document_registry


def test_empty_batch() -> None:
    assert build_document_registry({}) == []


def test_multiple_mixed_format_documents() -> None:
    uploaded_files = {
        "report.pdf": b"%PDF-1.7",
        "photo.jpg": b"\xff\xd8\xff",
        "rows.csv": b"name,amount\nA,1\nB,2\n",
    }

    registry = build_document_registry(uploaded_files)

    assert [entry["filename"] for entry in registry] == list(uploaded_files)
    assert [entry["file_type"] for entry in registry] == ["pdf", "jpeg", "csv"]
    assert all(entry["status"] == "detected" for entry in registry)


def test_failed_documents_do_not_stop_later_documents() -> None:
    registry = build_document_registry(
        {
            "empty.pdf": b"",
            "unsupported.txt": b"notes",
            "valid.png": b"\x89PNG\r\n\x1a\n",
        }
    )

    assert [entry["status"] for entry in registry] == [
        "failed", "failed", "detected",
    ]
    assert [entry["error"] for entry in registry] == [
        "Empty file", "Unsupported file format", None,
    ]
    assert registry[2]["file_type"] == "png"


def test_document_ids_are_unique_uuids() -> None:
    registry = build_document_registry(
        {"first.pdf": b"%PDF-1.7", "second.pdf": b"%PDF-1.7"}
    )

    identifiers = [str(entry["document_id"]) for entry in registry]
    assert len(set(identifiers)) == len(identifiers)
    assert all(uuid.UUID(identifier).version == 4 for identifier in identifiers)


def test_file_sizes_and_metadata_fields() -> None:
    content = b"%PDF-1.7"
    registry = build_document_registry({"REPORT.PDF": content})
    entry = registry[0]

    assert set(entry) == {
        "document_id", "filename", "extension", "file_type",
        "file_size_bytes", "status", "error",
    }
    assert entry["filename"] == "REPORT.PDF"
    assert entry["extension"] == ".pdf"
    assert entry["file_size_bytes"] == len(content)
    assert entry["file_type"] == "pdf"
    assert entry["status"] == "detected"
    assert entry["error"] is None


def test_registry_passes_custom_supported_formats() -> None:
    custom_config = ProcessingConfig(supported_formats={".dat": "pdf"})

    custom_entry = build_document_registry(
        {"report.dat": b"%PDF-1.7"}, config=custom_config
    )[0]
    default_entry = build_document_registry({"report.dat": b"%PDF-1.7"})[0]

    assert custom_entry["file_type"] == "pdf"
    assert custom_entry["status"] == "detected"
    assert default_entry["status"] == "failed"


def test_registry_passes_custom_csv_settings() -> None:
    content = "name;amount\nA;1\nB;2\n".encode("utf-16")
    custom_config = ProcessingConfig(
        csv_encodings=("utf-16",),
        csv_delimiters=";",
        csv_sample_size=8192,
    )

    entry = build_document_registry(
        {"rows.csv": content}, config=custom_config
    )[0]

    assert entry["file_type"] == "csv"
    assert entry["status"] == "detected"
    assert entry["file_size_bytes"] == len(content)
