"""Exercise native PDF processing with synthetic documents only."""

import json
from unittest.mock import patch

import pymupdf
import pytest

from app.config import ProcessingConfig
from app.document_processing.models import (
    DocumentResult,
    ExtractionMethod,
    ProcessingStatus,
)
from app.document_processing.pdf_processor import (
    extract_native_pdf_page,
    process_pdf,
)


def create_test_pdf(page_texts: list[str]) -> bytes:
    """Create a PDF with one page per supplied text value."""
    with pymupdf.open() as pdf:
        for text in page_texts:
            page = pdf.new_page()
            if text:
                page.insert_text((72, 72), text, fontsize=12)
        return pdf.tobytes()


def create_pdf_with_image(page_text: str = "") -> bytes:
    """Create one page with an embedded image and optional native text."""
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        if page_text:
            page.insert_text((72, 72), page_text, fontsize=12)
        pixmap = pymupdf.Pixmap(
            pymupdf.csRGB,
            pymupdf.IRect(0, 0, 100, 100),
            0,
        )
        pixmap.clear_with(200)
        page.insert_image(pymupdf.Rect(50, 50, 450, 450), pixmap=pixmap)
        return pdf.tobytes()


def create_mixed_pdf() -> bytes:
    """Create a native-text page followed by an image-only page."""
    with pymupdf.open() as pdf:
        first = pdf.new_page()
        first.insert_text((72, 72), "Native invoice text", fontsize=12)
        second = pdf.new_page()
        pixmap = pymupdf.Pixmap(
            pymupdf.csRGB,
            pymupdf.IRect(0, 0, 100, 100),
            0,
        )
        pixmap.clear_with(200)
        second.insert_image(pymupdf.Rect(50, 50, 450, 450), pixmap=pixmap)
        return pdf.tobytes()


@pytest.fixture(scope="module")
def thousand_page_pdf() -> tuple[bytes, list[str]]:
    expected = [
        f"Invoice document page {number}" for number in range(1, 1001)
    ]
    return create_test_pdf(expected), expected


# The following 18 tests reproduce the notebook scenarios.


def test_single_page_pdf() -> None:
    content = create_test_pdf(["Invoice Number: INV-001"])
    result = process_pdf("single.pdf", content)
    assert result.status == ProcessingStatus.SUCCESS
    assert result.metadata.page_count == 1
    assert len(result.pages) == 1
    assert "INV-001" in result.pages[0].text


def test_multiple_page_pdf() -> None:
    content = create_test_pdf(
        ["Invoice Number: INV-001", "Invoice Number: INV-002", "INV-003"]
    )
    result = process_pdf("multiple.pdf", content)
    assert result.metadata.page_count == 3
    assert len(result.pages) == 3
    assert result.metrics.successful_units == 3


def test_page_order() -> None:
    expected = ["First page", "Second page", "Third page"]
    result = process_pdf("ordered.pdf", create_test_pdf(expected))
    assert [page.page_number for page in result.pages] == [1, 2, 3]
    assert [page.text.strip() for page in result.pages] == expected


def test_native_extraction_method() -> None:
    result = process_pdf(
        "native.pdf", create_test_pdf(["Digital invoice content"])
    )
    assert result.pages[0].extraction_method == ExtractionMethod.NATIVE
    assert result.pages[0].ocr_confidence is None


def test_blank_page() -> None:
    result = process_pdf(
        "blank_page.pdf",
        create_test_pdf(["Invoice information", "", "Additional information"]),
    )
    assert result.status == ProcessingStatus.SUCCESS
    assert len(result.pages) == 3
    assert result.pages[1].page_number == 2
    assert not result.pages[1].text.strip()
    assert result.pages[1].warnings


def test_entirely_blank_pdf() -> None:
    result = process_pdf("blank.pdf", create_test_pdf(["", ""]))
    assert result.status == ProcessingStatus.FAILED
    assert len(result.pages) == 2
    assert any(
        error.error_code == "NO_TEXT_EXTRACTED" for error in result.errors
    )


def test_empty_pdf_file() -> None:
    result = process_pdf("empty.pdf", b"")
    assert result.status == ProcessingStatus.FAILED
    assert result.errors[0].error_code == "EMPTY_FILE"
    assert result.errors[0].message == "The PDF file is empty."


def test_corrupted_pdf() -> None:
    result = process_pdf(
        "corrupted.pdf", b"%PDF-1.7\nInvalid document content"
    )
    assert result.status == ProcessingStatus.FAILED
    assert result.errors


def test_password_protected_pdf() -> None:
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((72, 72), "Confidential invoice")
        content = pdf.tobytes(
            encryption=pymupdf.PDF_ENCRYPT_AES_256,
            owner_pw="owner-password",
            user_pw="test-password",
        )
    result = process_pdf("protected.pdf", content)
    assert result.status == ProcessingStatus.FAILED
    assert any(
        error.error_code == "PASSWORD_REQUIRED" for error in result.errors
    )


def test_image_only_pdf() -> None:
    result = process_pdf("image_only.pdf", create_pdf_with_image())
    assert result.status == ProcessingStatus.FAILED
    assert len(result.pages) == 1
    assert result.pages[0].extraction_method == ExtractionMethod.NONE
    assert any(
        error.error_code == "OCR_REQUIRED"
        for error in result.pages[0].errors
    )


def test_page_failure_isolation() -> None:
    content = create_test_pdf(["First page", "Second page", "Third page"])
    original_get_text = pymupdf.Page.get_text

    def simulated_get_text(
        page: pymupdf.Page, *args: object, **kwargs: object
    ) -> str:
        if page.number == 1:
            raise RuntimeError("Simulated page failure")
        return original_get_text(page, *args, **kwargs)

    with patch.object(pymupdf.Page, "get_text", new=simulated_get_text):
        result = process_pdf("partial.pdf", content)

    assert result.status == ProcessingStatus.PARTIAL_SUCCESS
    assert len(result.pages) == 3
    assert result.metrics.successful_units == 2
    assert result.metrics.failed_units == 1
    assert result.pages[1].page_number == 2
    assert result.pages[1].status == ProcessingStatus.FAILED
    assert result.pages[1].errors[0].error_code == "PDF_PAGE_ERROR"
    assert result.pages[2].text.strip() == "Third page"


def test_document_id_preservation() -> None:
    result = process_pdf(
        "invoice.pdf",
        create_test_pdf(["Invoice content"]),
        document_id="existing-document-id",
    )
    assert result.document_id == "existing-document-id"


def test_processing_metrics() -> None:
    result = process_pdf(
        "metrics.pdf", create_test_pdf(["Page one", "Page two"])
    )
    assert result.metrics.processing_time_seconds >= 0
    assert result.metrics.total_units == 2
    assert result.metrics.successful_units == 2
    assert all(page.processing_time_seconds >= 0 for page in result.pages)


def test_json_serialization() -> None:
    result = process_pdf(
        "invoice.pdf", create_test_pdf(["Invoice INV-001"])
    )
    data = json.loads(result.model_dump_json(indent=2))
    assert data["filename"] == "invoice.pdf"
    assert data["status"] == "success"
    assert data["pages"][0]["page_number"] == 1
    assert data["metrics"]["total_units"] == 1


def test_json_round_trip() -> None:
    result = process_pdf(
        "invoice.pdf", create_test_pdf(["Invoice INV-001"])
    )
    serialized = result.model_dump_json(exclude_computed_fields=True)
    restored = DocumentResult.model_validate_json(serialized)
    assert restored.document_id == result.document_id
    assert restored.pages[0].text == result.pages[0].text
    assert restored.pages[0].page_number == 1
    assert restored.metadata == result.metadata


def test_custom_configuration() -> None:
    result = process_pdf(
        "short_text.pdf",
        create_test_pdf(["Short text"]),
        config=ProcessingConfig(min_native_text_length=100),
    )
    assert result.status == ProcessingStatus.SUCCESS
    assert result.pages[0].text.strip() == "Short text"


def test_multipage_extraction_accuracy() -> None:
    expected = [
        "Invoice Number: INV-001",
        "Subtotal: 1000.00",
        "Tax: 250.00",
        "Total: 1250.00",
    ]
    result = process_pdf("accuracy.pdf", create_test_pdf(expected))
    assert [page.text.strip() for page in result.pages] == expected


def test_large_pdf(
    thousand_page_pdf: tuple[bytes, list[str]]
) -> None:
    content, expected = thousand_page_pdf
    result = process_pdf("large_1000_pages.pdf", content)
    assert result.status == ProcessingStatus.SUCCESS
    assert result.metadata.page_count == 1000
    assert len(result.pages) == 1000
    assert result.metrics.successful_units == 1000
    assert [page.page_number for page in result.pages] == list(range(1, 1001))
    assert [page.text.strip() for page in result.pages] == expected


# Additional boundaries for backend integration.


def test_mixed_native_and_image_only_pages() -> None:
    result = process_pdf("mixed.pdf", create_mixed_pdf())
    assert result.status == ProcessingStatus.PARTIAL_SUCCESS
    assert [page.status for page in result.pages] == [
        ProcessingStatus.SUCCESS, ProcessingStatus.FAILED,
    ]
    assert result.metrics.successful_units == 1
    assert result.metrics.failed_units == 1
    assert result.pages[1].errors[0].error_code == "OCR_REQUIRED"


def test_short_native_text_with_image() -> None:
    result = process_pdf(
        "short_with_image.pdf",
        create_pdf_with_image("Short text"),
        config=ProcessingConfig(min_native_text_length=100),
    )
    assert result.status == ProcessingStatus.PARTIAL_SUCCESS
    assert result.pages[0].status == ProcessingStatus.PARTIAL_SUCCESS
    assert result.pages[0].extraction_method == ExtractionMethod.NATIVE
    assert result.pages[0].text.strip() == "Short text"
    assert result.pages[0].errors[0].error_code == "OCR_REQUIRED"
    assert result.metrics.partial_units == 1


def test_page_count_matches_metrics() -> None:
    result = process_pdf(
        "mixed.pdf",
        create_test_pdf(["First page", "", "Third page"]),
    )
    assert result.metadata.page_count == len(result.pages)
    assert result.metrics.total_units == len(result.pages)
    assert result.metrics.total_units == (
        result.metrics.successful_units
        + result.metrics.partial_units
        + result.metrics.failed_units
    )


def test_document_opened_once_and_closed() -> None:
    content = create_test_pdf(["Page one", "Page two"])
    original_open = pymupdf.open
    opened: list[pymupdf.Document] = []

    def tracking_open(*args: object, **kwargs: object) -> pymupdf.Document:
        document = original_open(*args, **kwargs)
        opened.append(document)
        return document

    with patch(
        "app.document_processing.pdf_processor.pymupdf.open",
        side_effect=tracking_open,
    ):
        result = process_pdf("cleanup.pdf", content)

    assert result.status == ProcessingStatus.SUCCESS
    assert len(opened) == 1
    assert opened[0].is_closed


def test_non_pdf_content_directly_supplied() -> None:
    result = process_pdf("not_pdf.pdf", b"not a PDF")
    assert result.status == ProcessingStatus.FAILED
    assert result.metadata.file_size_bytes == len(b"not a PDF")
    assert result.errors
    assert result.errors[0].error_code == "PDF_PROCESSING_ERROR"


def test_exact_native_text_preserved() -> None:
    content = create_test_pdf(["Invoice ABC-123"])
    with pymupdf.open(stream=content, filetype="pdf") as pdf:
        expected = pdf.load_page(0).get_text("text")
    result = process_pdf("exact.pdf", content)
    assert result.pages[0].text == expected


def test_extract_native_pdf_page_directly() -> None:
    content = create_test_pdf(["Native page"])
    with pymupdf.open(stream=content, filetype="pdf") as pdf:
        page_result = extract_native_pdf_page(pdf.load_page(0))
    assert page_result.page_number == 1
    assert page_result.text.strip() == "Native page"
    assert page_result.extraction_method == ExtractionMethod.NATIVE
