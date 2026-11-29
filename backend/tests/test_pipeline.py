"""Test independent document registry creation with synthetic file bytes."""

from io import BytesIO
import uuid
from unittest.mock import patch

import cv2
import numpy as np
import pandas as pd
from PIL import Image
import pymupdf
import pytest
import xlwt

from app.config import DEFAULT_CONFIG, ProcessingConfig
from app.document_processing.models import (
    BatchResult,
    DocumentMetadata,
    DocumentResult,
    ProcessingStatus,
)
from app.document_processing.pipeline import (
    UnifiedBatchResult,
    build_document_registry,
    process_batch,
)
from app.document_processing.tabular_models import TabularResult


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


def _document_result(
    filename: str, document_id: str, status: ProcessingStatus
) -> DocumentResult:
    return DocumentResult(
        document_id=document_id,
        filename=filename,
        status=status,
        metadata=DocumentMetadata(file_size_bytes=8),
    )


def test_process_batch_empty() -> None:
    result = process_batch({})
    assert isinstance(result, UnifiedBatchResult)
    assert not isinstance(result, BatchResult)
    assert result.documents == []
    assert result.total_documents == 0
    assert result.successful_documents == 0
    assert result.partially_successful_documents == 0
    assert result.failed_documents == 0
    assert result.processing_time_seconds >= 0
    assert uuid.UUID(result.batch_id).version == 4


def test_process_batch_counts_mixed_result_types() -> None:
    files = {
        "success.pdf": b"%PDF-1.7",
        "partial.csv": b"ID,Amount\n0001,10\n",
        "failed.pdf": b"%PDF-1.7",
    }

    def routed_result(
        filename: str,
        content: bytes,
        config: ProcessingConfig,
        document_id: str,
        registry_entry: dict[str, str | int | None],
    ) -> DocumentResult | TabularResult:
        assert registry_entry["document_id"] == document_id
        if filename == "partial.csv":
            return TabularResult(
                document_id=document_id,
                filename=filename,
                file_type="csv",
                status=ProcessingStatus.PARTIAL_SUCCESS,
                metadata=DocumentMetadata(file_size_bytes=len(content)),
                dataframes={"partial": pd.DataFrame([["ID"], ["0001"]])},
            )
        status = (
            ProcessingStatus.SUCCESS
            if filename == "success.pdf"
            else ProcessingStatus.FAILED
        )
        return _document_result(filename, document_id, status)

    with patch(
        "app.document_processing.pipeline.process_document",
        side_effect=routed_result,
    ):
        result = process_batch(files)
    assert [item.filename for item in result.documents] == list(files)
    assert result.total_documents == 3
    assert result.successful_documents == 1
    assert result.partially_successful_documents == 1
    assert result.failed_documents == 1
    assert isinstance(result.documents[1], TabularResult)
    assert isinstance(result.documents[1].dataframes["partial"], pd.DataFrame)
    assert result.processing_time_seconds >= 0


def test_process_batch_isolates_router_exception() -> None:
    files = {
        "first.pdf": b"%PDF-1.7",
        "second.pdf": b"%PDF-1.7",
        "third.pdf": b"%PDF-1.7",
    }

    def routed_result(
        filename: str,
        content: bytes,
        config: ProcessingConfig,
        document_id: str,
        registry_entry: dict[str, str | int | None],
    ) -> DocumentResult:
        if filename == "second.pdf":
            raise RuntimeError("Simulated routing failure")
        return _document_result(
            filename, document_id, ProcessingStatus.SUCCESS
        )

    with patch(
        "app.document_processing.pipeline.process_document",
        side_effect=routed_result,
    ):
        result = process_batch(files)
    assert [item.filename for item in result.documents] == list(files)
    assert result.successful_documents == 2
    assert result.failed_documents == 1
    failed = result.documents[1]
    assert isinstance(failed, DocumentResult)
    assert failed.errors[0].error_code == "BATCH_DOCUMENT_ERROR"
    assert result.documents[2].status == ProcessingStatus.SUCCESS
    identifiers = [item.document_id for item in result.documents]
    assert len(set(identifiers)) == 3
    assert all(uuid.UUID(identifier).version == 4 for identifier in identifiers)


def test_batch_isolates_unexpected_detection_exception() -> None:
    from app.document_processing.router import detect_file_type

    files = {
        "first.pdf": b"%PDF-1.7",
        "broken.csv": b"ID,Amount\n0001,10\n",
        "after.csv": b"ID,Amount\n0002,20\n",
    }

    def flaky_detection(
        filename: str, content: bytes, config: ProcessingConfig
    ) -> dict[str, str | None]:
        if filename == "broken.csv":
            raise RuntimeError("unexpected detector failure")
        return detect_file_type(filename, content, config=config)

    def processed_pdf(
        filename: str,
        content: bytes,
        config: ProcessingConfig,
        document_id: str,
    ) -> DocumentResult:
        return _document_result(filename, document_id, ProcessingStatus.SUCCESS)

    with (
        patch(
            "app.document_processing.pipeline.detect_file_type",
            side_effect=flaky_detection,
        ),
        patch("app.document_processing.router.detect_file_type") as second_detection,
        patch(
            "app.document_processing.router.process_pdf",
            side_effect=processed_pdf,
        ),
    ):
        registry = build_document_registry(files)
        result = process_batch(files)

    assert [entry["filename"] for entry in registry] == list(files)
    assert [entry["status"] for entry in registry] == [
        "detected", "failed", "detected",
    ]
    assert "RuntimeError: unexpected detector failure" in str(
        registry[1]["error"]
    )
    assert registry[1]["file_size_bytes"] == len(files["broken.csv"])
    assert all(uuid.UUID(str(entry["document_id"])).version == 4 for entry in registry)
    assert [item.filename for item in result.documents] == list(files)
    assert result.successful_documents == 2
    assert result.failed_documents == 1
    assert result.documents[0].status == ProcessingStatus.SUCCESS
    failed = result.documents[1]
    assert isinstance(failed, DocumentResult)
    assert failed.status == ProcessingStatus.FAILED
    assert failed.metadata.file_size_bytes == len(files["broken.csv"])
    assert failed.errors[0].error_code == "FILE_DETECTION_FAILED"
    assert "RuntimeError: unexpected detector failure" in failed.errors[0].message
    assert isinstance(result.documents[2], TabularResult)
    assert result.documents[2].dataframes["after"].iloc[1, 0] == "0002"
    identifiers = [item.document_id for item in result.documents]
    assert len(set(identifiers)) == len(files)
    assert all(uuid.UUID(identifier).version == 4 for identifier in identifiers)
    second_detection.assert_not_called()


def test_process_batch_retains_rejected_documents() -> None:
    result = process_batch(
        {
            "unknown.txt": b"notes",
            "malformed.csv": b'Product,Price\n"unclosed,100',
            "empty.pdf": b"",
        }
    )
    assert result.total_documents == 3
    assert result.failed_documents == 3
    assert [item.filename for item in result.documents] == [
        "unknown.txt", "malformed.csv", "empty.pdf",
    ]
    assert all(
        isinstance(item, DocumentResult) for item in result.documents
    )
    assert all(
        item.errors[0].error_code == "FILE_DETECTION_FAILED"
        for item in result.documents
    )


def test_batch_detects_each_document_once() -> None:
    from app.document_processing.router import detect_file_type

    with (
        patch(
            "app.document_processing.pipeline.detect_file_type",
            wraps=detect_file_type,
        ) as pipeline_detection,
        patch(
            "app.document_processing.router.detect_file_type"
        ) as router_detection,
        patch(
            "app.document_processing.router.process_pdf",
            return_value=_document_result(
                "invoice.pdf", "routed-id", ProcessingStatus.SUCCESS
            ),
        ),
    ):
        result = process_batch({"invoice.pdf": b"%PDF-1.7"})
    assert result.total_documents == 1
    pipeline_detection.assert_called_once()
    router_detection.assert_not_called()


def test_batch_passes_custom_configuration_to_routing() -> None:
    config = ProcessingConfig(supported_formats={".dat": "pdf"})
    with patch(
        "app.document_processing.router.process_pdf",
        return_value=_document_result(
            "custom.dat", "custom-id", ProcessingStatus.SUCCESS
        ),
    ) as processor:
        result = process_batch({"custom.dat": b"%PDF-1.7"}, config=config)
    assert result.successful_documents == 1
    assert processor.call_args.kwargs["config"] is config


@pytest.fixture(scope="module")
def tesseract_ready() -> None:
    import pytesseract

    try:
        pytesseract.get_tesseract_version()
        languages = pytesseract.get_languages(config="")
    except (pytesseract.TesseractNotFoundError, pytesseract.TesseractError):
        pytest.skip("Tesseract executable or language data unavailable")
    if "eng" not in languages:
        pytest.skip("Tesseract English language data unavailable")


def _real_mixed_files() -> dict[str, bytes]:
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((72, 72), "Digital invoice", fontsize=12)
        pdf_content = pdf.tobytes()

    image = np.full((500, 800, 3), 255, dtype=np.uint8)
    cv2.putText(
        image, "INVOICE INV-001", (50, 80),
        cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 0, 0), 2,
    )
    cv2.putText(
        image, "Total: 1250.00", (50, 150),
        cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 0), 2,
    )
    with BytesIO() as buffer:
        Image.fromarray(image).save(buffer, format="PNG")
        image_content = buffer.getvalue()

    with BytesIO() as buffer:
        with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
            pd.DataFrame([["ID", "000123"], ["Total", 10]]).to_excel(
                writer, index=False, header=False, sheet_name="Invoice"
            )
        xlsx_content = buffer.getvalue()

    workbook = xlwt.Workbook()
    sheet = workbook.add_sheet("Legacy")
    sheet.write(0, 0, "ID")
    sheet.write(0, 1, "000456")
    with BytesIO() as buffer:
        workbook.save(buffer)
        xls_content = buffer.getvalue()

    return {
        "digital.pdf": pdf_content,
        "invoice.png": image_content,
        "modern.xlsx": xlsx_content,
        "legacy.xls": xls_content,
        "records.csv": b"ID,Amount\n000789,10\n",
    }


def test_real_mixed_file_batch(tesseract_ready: None) -> None:
    files = _real_mixed_files()
    result = process_batch(files)
    assert isinstance(result, UnifiedBatchResult)
    assert result.total_documents == 5
    assert result.successful_documents == 5
    assert result.partially_successful_documents == 0
    assert result.failed_documents == 0
    assert [item.filename for item in result.documents] == list(files)
    assert all(
        item.metadata.file_size_bytes == len(files[item.filename])
        for item in result.documents
    )
    identifiers = [item.document_id for item in result.documents]
    assert len(set(identifiers)) == 5
    assert all(uuid.UUID(identifier).version == 4 for identifier in identifiers)

    assert isinstance(result.documents[0], DocumentResult)
    assert "Digital invoice" in result.documents[0].pages[0].text
    assert isinstance(result.documents[1], DocumentResult)
    assert "INVOICE" in result.documents[1].pages[0].text.upper()
    for item in result.documents[2:]:
        assert isinstance(item, TabularResult)
    assert result.documents[2].dataframes["Invoice"].iloc[0, 1] == "000123"
    assert result.documents[3].dataframes["Legacy"].iloc[0, 1] == "000456"
    assert result.documents[4].dataframes["records"].iloc[1, 0] == "000789"
