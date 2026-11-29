"""Exercise Task 1 routing across real synthetic document formats."""

from io import BytesIO
from unittest.mock import patch
from uuid import UUID

import cv2
import numpy as np
from PIL import Image
import pytest

from app.document_processing.models import (
    DocumentResult,
    ExtractionMethod,
    PageResult,
    ProcessingStatus,
)
from app.document_processing.pipeline import process_batch
from app.document_processing.tabular_models import TabularResult
from test_excel_processor import create_test_xls, create_test_xlsx
from test_image_processor import create_test_image_bytes, create_test_tiff
from test_pdf_processor import (
    create_mixed_test_pdf,
    create_scanned_test_pdf,
    create_test_pdf,
)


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


def test_complete_mixed_format_batch(tesseract_ready: None) -> None:
    files = {
        "digital.pdf": create_test_pdf(["DIGITAL-001", "DIGITAL-002"]),
        "scanned.pdf": create_scanned_test_pdf(page_count=2),
        "mixed.pdf": create_mixed_test_pdf(),
        "photo.jpg": create_test_image_bytes("JPEG"),
        "image.png": create_test_image_bytes("PNG"),
        "frames.tiff": create_test_tiff(),
        "book.xlsx": create_test_xlsx(),
        "legacy.xls": create_test_xls(),
        "single.csv": b"ID\n000123\n000456\n",
        "irregular.csv": (
            b'INVOICE\nInvoice Number,000123\n\n'
            b'Product,Quantity,Price\n"Mouse, wireless",2,50\n'
        ),
    }

    result = process_batch(files)

    assert result.total_documents == len(files)
    assert result.successful_documents == len(files)
    assert result.partially_successful_documents == 0
    assert result.failed_documents == 0
    assert [item.filename for item in result.documents] == list(files)
    ids = [item.document_id for item in result.documents]
    assert len(set(ids)) == len(files)
    assert all(UUID(document_id).version == 4 for document_id in ids)
    assert all(
        item.metadata.file_size_bytes == len(files[item.filename])
        for item in result.documents
    )

    digital, scanned, mixed, jpeg, png, tiff = result.documents[:6]
    assert all(
        isinstance(item, DocumentResult)
        for item in (digital, scanned, mixed, jpeg, png, tiff)
    )
    assert [page.page_number for page in digital.pages] == [1, 2]
    assert [page.text.strip() for page in digital.pages] == [
        "DIGITAL-001", "DIGITAL-002",
    ]
    assert [page.page_number for page in scanned.pages] == [1, 2]
    assert all(page.extraction_method == ExtractionMethod.OCR for page in scanned.pages)
    assert all("INVOICE" in page.text.upper() for page in scanned.pages)
    assert [page.page_number for page in mixed.pages] == [1, 2, 3, 4]
    assert [page.extraction_method for page in mixed.pages] == [
        ExtractionMethod.NATIVE,
        ExtractionMethod.OCR,
        ExtractionMethod.MIXED,
        ExtractionMethod.NONE,
    ]
    assert all("INVOICE" in item.pages[0].text.upper() for item in (jpeg, png))
    assert [page.page_number for page in tiff.pages] == [1, 2, 3]
    assert all(
        f"PAGE {number}" in page.text.upper()
        for number, page in enumerate(tiff.pages, start=1)
    )

    xlsx, xls, single, irregular = result.documents[6:]
    assert all(
        isinstance(item, TabularResult)
        for item in (xlsx, xls, single, irregular)
    )
    assert set(xlsx.dataframes) == {"Invoice", "Summary"}
    assert xlsx.dataframes["Invoice"].iloc[0, 1] == "000123"
    assert xlsx.dataframes["Summary"].iloc[0, 1] == "DKK"
    assert xls.dataframes["Invoice"].iloc[0, 1] == "000456"
    assert single.dataframes["single"].shape == (3, 1)
    assert single.dataframes["single"].iloc[1, 0] == "000123"
    assert irregular.dataframes["irregular"].shape == (5, 3)
    assert irregular.dataframes["irregular"].iloc[2].isna().all()
    assert irregular.dataframes["irregular"].iloc[4, 0] == "Mouse, wireless"


def test_batch_aggregates_partial_success_and_failures() -> None:
    files = {
        "scanned.pdf": create_scanned_test_pdf(page_count=2),
        "records.csv": b"ID,Amount\n000123,10\n",
        "unsupported.txt": b"notes",
    }

    def fail_second_page(
        image: np.ndarray, page_number: int, **_kwargs: object
    ) -> PageResult:
        if page_number == 2:
            raise RuntimeError("synthetic OCR failure")
        return PageResult(
            page_number=page_number,
            status=ProcessingStatus.SUCCESS,
            extraction_method=ExtractionMethod.OCR,
            text="INVOICE INV-001",
        )

    with patch(
        "app.document_processing.pdf_processor.process_image_frame",
        side_effect=fail_second_page,
    ):
        result = process_batch(files)

    assert [item.filename for item in result.documents] == list(files)
    assert result.total_documents == 3
    assert result.successful_documents == 1
    assert result.partially_successful_documents == 1
    assert result.failed_documents == 1
    pdf = result.documents[0]
    assert isinstance(pdf, DocumentResult)
    assert [page.status for page in pdf.pages] == [
        ProcessingStatus.SUCCESS, ProcessingStatus.FAILED,
    ]
    assert pdf.metrics.successful_units == 1
    assert pdf.metrics.failed_units == 1
    assert isinstance(result.documents[1], TabularResult)
    assert result.documents[1].dataframes["records"].iloc[1, 0] == "000123"
    assert isinstance(result.documents[2], DocumentResult)
    assert result.documents[2].errors[0].error_code == "FILE_DETECTION_FAILED"


def test_batch_retains_invalid_documents_and_continues() -> None:
    files = {
        "empty.pdf": b"",
        "corrupted.pdf": b"%PDF-this is not a real document",
        "unsupported.txt": b"notes",
        "mismatch.jpg": b"%PDF-1.7",
        "valid.csv": b"ID,Amount\n000123,10\n",
    }

    result = process_batch(files)

    assert [item.filename for item in result.documents] == list(files)
    assert result.successful_documents == 1
    assert result.failed_documents == 4
    assert all(item.status == ProcessingStatus.FAILED for item in result.documents[:4])
    assert result.documents[1].errors[0].error_code == "PDF_PROCESSING_ERROR"
    assert isinstance(result.documents[4], TabularResult)


def test_poor_quality_image_returns_structured_result(tesseract_ready: None) -> None:
    image = np.full((500, 800, 3), 230, dtype=np.uint8)
    cv2.putText(
        image, "INVOICE", (50, 100),
        cv2.FONT_HERSHEY_SIMPLEX, 1.0, (205, 205, 205), 1,
    )
    image = cv2.GaussianBlur(image, (11, 11), 0)
    with BytesIO() as buffer:
        Image.fromarray(image).save(buffer, format="PNG")
        content = buffer.getvalue()

    result = process_batch({"low_contrast.png": content})

    assert result.total_documents == 1
    document = result.documents[0]
    assert isinstance(document, DocumentResult)
    assert document.metadata.page_count == 1
    assert len(document.pages) == 1
    assert document.metrics.total_units == 1
    if document.pages[0].text.strip():
        assert document.status in {
            ProcessingStatus.SUCCESS, ProcessingStatus.PARTIAL_SUCCESS,
        }
    else:
        assert document.status == ProcessingStatus.FAILED
        assert any(error.error_code == "NO_TEXT_EXTRACTED" for error in document.errors)
