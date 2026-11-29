"""Exercise native PDF processing with synthetic documents only."""

from io import BytesIO
import json
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image
import pymupdf
import pytest

from app.config import ProcessingConfig
from app.document_processing.models import (
    DocumentResult,
    ExtractionMethod,
    PageResult,
    ProcessingStatus,
)
from app.document_processing.pdf_processor import (
    extract_native_pdf_page,
    process_pdf,
    requires_pdf_ocr,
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


def create_scanned_test_pdf(page_count: int = 1) -> bytes:
    """Create image-only PDF pages with known synthetic text."""
    with pymupdf.open() as pdf:
        for page_number in range(1, page_count + 1):
            image = np.full((500, 800, 3), 255, dtype=np.uint8)
            cv2.putText(
                image, "INVOICE INV-001", (50, 80),
                cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 0, 0), 2,
            )
            cv2.putText(
                image, "Total: 1250.00", (50, 150),
                cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 0), 2,
            )
            cv2.putText(
                image, f"PAGE {page_number}", (50, 230),
                cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 0, 0), 2,
            )
            with BytesIO() as buffer:
                Image.fromarray(image).save(buffer, format="PNG")
                image_bytes = buffer.getvalue()
            page = pdf.new_page(width=576, height=360)
            page.insert_image(page.rect, stream=image_bytes)
        return pdf.tobytes()


def create_mixed_test_pdf() -> bytes:
    """Create native, scanned, mixed, and blank pages in that order."""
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
        image_bytes = buffer.getvalue()

    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text(
            (50, 50), "Digital invoice reference DIGITAL-001", fontsize=16
        )
        page = pdf.new_page(width=576, height=360)
        page.insert_image(page.rect, stream=image_bytes)
        page = pdf.new_page()
        page.insert_text(
            (50, 50), "Native invoice reference MIXED-001", fontsize=16
        )
        page.insert_image(
            pymupdf.Rect(50, 100, 550, 412.5), stream=image_bytes
        )
        pdf.new_page()
        return pdf.tobytes()


@pytest.fixture(scope="module")
def thousand_page_pdf() -> tuple[bytes, list[str]]:
    expected = [
        f"Invoice document page {number}" for number in range(1, 1001)
    ]
    return create_test_pdf(expected), expected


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
    assert result.errors[0].message == (
        "No usable text was recovered from the PDF."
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
    content = create_pdf_with_image()
    with pymupdf.open(stream=content, filetype="pdf") as pdf:
        page = pdf.load_page(0)
        result = extract_native_pdf_page(page)
        assert result.status == ProcessingStatus.FAILED
        assert result.extraction_method == ExtractionMethod.NONE
        assert any(error.error_code == "OCR_REQUIRED" for error in result.errors)
        assert requires_pdf_ocr(page, result)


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
    content = create_mixed_pdf()
    with pymupdf.open(stream=content, filetype="pdf") as pdf:
        native_pages = [
            extract_native_pdf_page(pdf.load_page(index))
            for index in range(2)
        ]
    assert [page.status for page in native_pages] == [
        ProcessingStatus.SUCCESS, ProcessingStatus.FAILED,
    ]
    assert native_pages[1].errors[0].error_code == "OCR_REQUIRED"


def test_short_native_text_with_image() -> None:
    content = create_pdf_with_image("Short text")
    with pymupdf.open(stream=content, filetype="pdf") as pdf:
        result = extract_native_pdf_page(
            pdf.load_page(0),
            ProcessingConfig(min_native_text_length=100),
        )
    assert result.status == ProcessingStatus.PARTIAL_SUCCESS
    assert result.extraction_method == ExtractionMethod.NATIVE
    assert result.text.strip() == "Short text"
    assert result.errors[0].error_code == "OCR_REQUIRED"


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


# Step 8 scanned and mixed PDF processing scenarios.


def test_digital_pdf_without_ocr() -> None:
    content = create_test_pdf(["Digital invoice reference DIGITAL-001"])
    with patch(
        "app.document_processing.pdf_processor.process_image_frame"
    ) as ocr_call:
        result = process_pdf("digital.pdf", content)
        ocr_call.assert_not_called()
    assert result.status == ProcessingStatus.SUCCESS
    assert result.pages[0].extraction_method == ExtractionMethod.NATIVE
    assert "DIGITAL-001" in result.pages[0].text


def test_scanned_pdf_ocr(tesseract_ready: None) -> None:
    result = process_pdf(
        "scanned.pdf",
        create_scanned_test_pdf(page_count=2),
        use_preprocessing=False,
    )
    assert result.status == ProcessingStatus.SUCCESS
    assert result.metadata.page_count == 2
    assert result.metrics.successful_units == 2
    assert [page.page_number for page in result.pages] == [1, 2]
    for index, page in enumerate(result.pages, start=1):
        assert page.extraction_method == ExtractionMethod.OCR
        assert "INVOICE" in page.text.upper()
        assert "1250.00" in page.text
        assert f"PAGE {index}" in page.text.upper()
        assert page.ocr_confidence is not None


def test_mixed_pdf_processing(tesseract_ready: None) -> None:
    result = process_pdf(
        "mixed.pdf",
        create_mixed_test_pdf(),
        document_id="mixed-test-001",
        use_preprocessing=False,
    )
    assert result.status == ProcessingStatus.SUCCESS
    assert result.document_id == "mixed-test-001"
    assert result.metadata.page_count == 4
    assert [page.page_number for page in result.pages] == [1, 2, 3, 4]
    assert [page.extraction_method for page in result.pages] == [
        ExtractionMethod.NATIVE,
        ExtractionMethod.OCR,
        ExtractionMethod.MIXED,
        ExtractionMethod.NONE,
    ]
    assert "DIGITAL-001" in result.pages[0].text
    assert "INVOICE" in result.pages[1].text.upper()
    assert "MIXED-001" in result.pages[2].text
    assert "1250.00" in result.pages[2].text
    assert any(
        "Repeated content may be present" in warning
        for warning in result.pages[2].warnings
    )


def test_pdf_blank_page_without_ocr() -> None:
    content = create_test_pdf(["Digital document", ""])
    with patch(
        "app.document_processing.pdf_processor.process_image_frame"
    ) as ocr_call:
        result = process_pdf("blank_page.pdf", content)
        ocr_call.assert_not_called()
    assert result.status == ProcessingStatus.SUCCESS
    blank_page = result.pages[1]
    assert not blank_page.text.strip()
    assert blank_page.extraction_method == ExtractionMethod.NONE
    assert blank_page.warnings


def test_native_text_preserved_after_ocr_failure() -> None:
    with patch(
        "app.document_processing.pdf_processor.process_image_frame",
        side_effect=RuntimeError("Simulated OCR failure"),
    ):
        result = process_pdf("mixed_ocr_failure.pdf", create_mixed_test_pdf())
    mixed_page = result.pages[2]
    assert result.status == ProcessingStatus.PARTIAL_SUCCESS
    assert mixed_page.status == ProcessingStatus.PARTIAL_SUCCESS
    assert mixed_page.extraction_method == ExtractionMethod.NATIVE
    assert "MIXED-001" in mixed_page.text
    assert mixed_page.errors[0].error_code == "PDF_OCR_ERROR"
    assert mixed_page.ocr_confidence is None


def test_pdf_ocr_failure_isolation() -> None:
    content = create_scanned_test_pdf(page_count=3)

    def simulated_ocr(
        image: np.ndarray,
        page_number: int,
        config: ProcessingConfig,
        use_preprocessing: bool,
    ) -> PageResult:
        if page_number == 2:
            raise RuntimeError("Simulated page OCR failure")
        return PageResult(
            page_number=page_number,
            status=ProcessingStatus.SUCCESS,
            extraction_method=ExtractionMethod.OCR,
            text=f"PAGE {page_number}",
            ocr_confidence=95.0,
        )

    with patch(
        "app.document_processing.pdf_processor.process_image_frame",
        side_effect=simulated_ocr,
    ):
        result = process_pdf("partial_scanned.pdf", content)
    assert result.status == ProcessingStatus.PARTIAL_SUCCESS
    assert len(result.pages) == 3
    assert result.metrics.successful_units == 2
    assert result.metrics.failed_units == 1
    assert result.pages[1].status == ProcessingStatus.FAILED
    assert result.pages[1].errors[0].error_code == "PDF_OCR_ERROR"
    assert result.pages[2].text == "PAGE 3"


def test_pdf_render_pixel_limit() -> None:
    content = create_scanned_test_pdf()
    config = ProcessingConfig(max_image_pixels=100)
    with patch.object(pymupdf.Page, "get_pixmap") as render_call:
        result = process_pdf("oversized.pdf", content, config=config)
        render_call.assert_not_called()
    assert result.status == ProcessingStatus.FAILED
    assert result.metrics.failed_units == 1
    assert any(
        error.error_code == "PDF_OCR_ERROR"
        for error in result.pages[0].errors
    )


def test_resolved_ocr_candidate_errors() -> None:
    mocked_result = PageResult(
        page_number=1,
        status=ProcessingStatus.SUCCESS,
        extraction_method=ExtractionMethod.OCR,
        text="INVOICE INV-001",
        ocr_confidence=95.0,
    )
    with patch(
        "app.document_processing.pdf_processor.process_image_frame",
        return_value=mocked_result,
    ) as ocr_call:
        result = process_pdf(
            "resolved.pdf",
            create_scanned_test_pdf(),
            use_preprocessing=False,
        )
    assert result.status == ProcessingStatus.SUCCESS
    assert ocr_call.call_args.kwargs["use_preprocessing"] is False
    assert not result.pages[0].errors
    assert "Potential OCR candidate." not in result.pages[0].warnings


def test_mixed_page_preserves_both_raw_outputs() -> None:
    content = create_pdf_with_image("Native text")
    mocked_result = PageResult(
        page_number=1,
        status=ProcessingStatus.SUCCESS,
        extraction_method=ExtractionMethod.OCR,
        text="OCR text\n",
        ocr_confidence=90.0,
    )
    with patch(
        "app.document_processing.pdf_processor.process_image_frame",
        return_value=mocked_result,
    ):
        result = process_pdf("mixed_page.pdf", content)
    assert result.status == ProcessingStatus.SUCCESS
    assert result.pages[0].extraction_method == ExtractionMethod.MIXED
    assert result.pages[0].text == "Native text\n\n\nOCR text\n"
    assert result.pages[0].ocr_confidence == 90.0
    assert any(
        "Repeated content may be present" in warning
        for warning in result.pages[0].warnings
    )


def test_ocr_with_no_additional_text_preserves_native() -> None:
    content = create_pdf_with_image("Native text")
    mocked_result = PageResult(
        page_number=1,
        status=ProcessingStatus.SUCCESS,
        extraction_method=ExtractionMethod.OCR,
        text="",
    )
    with patch(
        "app.document_processing.pdf_processor.process_image_frame",
        return_value=mocked_result,
    ):
        result = process_pdf("native_only.pdf", content)
    assert result.status == ProcessingStatus.SUCCESS
    assert result.pages[0].extraction_method == ExtractionMethod.NATIVE
    assert result.pages[0].text.strip() == "Native text"
    assert "OCR produced no additional text." in result.pages[0].warnings
