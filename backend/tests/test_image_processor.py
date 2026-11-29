"""Test image document processing with synthetic images and TIFF frames."""

from io import BytesIO
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image, ImageOps
import pytest

from app.config import ProcessingConfig
from app.document_processing.image_processor import (
    decode_image_frame,
    process_image,
    process_image_frame,
)
from app.document_processing.models import (
    ExtractionMethod,
    PageResult,
    ProcessingError,
    ProcessingStatus,
)


def create_test_image() -> np.ndarray:
    image = np.full((500, 800, 3), 255, dtype=np.uint8)
    cv2.putText(
        image, "INVOICE INV-001", (50, 80),
        cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 0, 0), 2,
    )
    cv2.putText(
        image, "Total: 1250.00", (50, 150),
        cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 0), 2,
    )
    return image


def create_test_image_bytes(image_format: str = "PNG") -> bytes:
    with BytesIO() as buffer:
        Image.fromarray(create_test_image()).save(buffer, format=image_format)
        return buffer.getvalue()


def create_test_tiff() -> bytes:
    frames: list[Image.Image] = []
    for page_number in range(1, 4):
        image = create_test_image()
        cv2.putText(
            image, f"PAGE {page_number}", (50, 230),
            cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 0, 0), 2,
        )
        frames.append(Image.fromarray(image))
    with BytesIO() as buffer:
        frames[0].save(
            buffer,
            format="TIFF",
            save_all=True,
            append_images=frames[1:],
        )
        return buffer.getvalue()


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


@pytest.fixture(scope="module")
def tiff_content() -> bytes:
    return create_test_tiff()


def successful_page(page_number: int = 1, text: str = "INVOICE") -> PageResult:
    return PageResult(
        page_number=page_number,
        status=ProcessingStatus.SUCCESS,
        extraction_method=ExtractionMethod.OCR,
        text=text,
    )


@pytest.mark.parametrize(
    ("filename", "image_format"),
    [("invoice.jpg", "JPEG"), ("invoice.jpeg", "JPEG"), ("invoice.png", "PNG")],
)
def test_single_image_processing(
    filename: str, image_format: str, tesseract_ready: None
) -> None:
    result = process_image(
        filename,
        create_test_image_bytes(image_format),
        use_preprocessing=False,
    )
    assert result.status == ProcessingStatus.SUCCESS
    assert result.metadata.page_count == 1
    assert len(result.pages) == 1
    page = result.pages[0]
    assert page.page_number == 1
    assert page.extraction_method == ExtractionMethod.OCR
    assert "INVOICE" in page.text.upper()
    assert "1250.00" in page.text


def test_multi_page_tiff_processing(
    tiff_content: bytes, tesseract_ready: None
) -> None:
    result = process_image("invoice.tiff", tiff_content, use_preprocessing=False)
    assert result.status == ProcessingStatus.SUCCESS
    assert result.metadata.page_count == 3
    assert len(result.pages) == 3
    assert [page.page_number for page in result.pages] == [1, 2, 3]
    for index, page in enumerate(result.pages, start=1):
        assert f"PAGE {index}" in page.text.upper()
    assert result.metrics.successful_units == 3
    assert result.metrics.failed_units == 0


def test_image_metadata_preservation() -> None:
    content = create_test_image_bytes()
    with patch(
        "app.document_processing.image_processor.extract_ocr_page",
        return_value=successful_page(),
    ):
        result = process_image(
            "invoice.png", content, document_id="image-test-001"
        )
    assert result.document_id == "image-test-001"
    assert result.filename == "invoice.png"
    assert result.file_type == "png"
    assert result.metadata.file_size_bytes == len(content)
    assert result.metadata.page_count == 1
    assert result.metrics.processing_time_seconds > 0
    assert result.metrics.total_units == len(result.pages)


@pytest.mark.parametrize(
    ("content", "error_code"),
    [(b"", "EMPTY_FILE"), (b"invalid image content", "IMAGE_PROCESSING_ERROR")],
)
def test_empty_and_corrupted_images(
    content: bytes, error_code: str
) -> None:
    result = process_image("invalid.png", content)
    assert result.status == ProcessingStatus.FAILED
    assert result.errors[0].error_code == error_code
    assert not result.pages


def test_image_format_mismatch() -> None:
    result = process_image(
        "incorrect.jpg",
        create_test_image_bytes("PNG"),
    )
    assert result.status == ProcessingStatus.FAILED
    assert result.errors[0].error_code == "IMAGE_FORMAT_MISMATCH"
    assert result.errors[0].message == "Expected jpeg, but detected png."


def test_image_processing_pixel_limit() -> None:
    result = process_image(
        "oversized.png",
        create_test_image_bytes(),
        config=ProcessingConfig(max_image_pixels=100),
    )
    assert result.status == ProcessingStatus.FAILED
    assert result.metadata.page_count == 1
    assert len(result.pages) == 1
    assert result.pages[0].status == ProcessingStatus.FAILED
    assert result.metrics.failed_units == 1
    assert result.pages[0].errors[0].error_code == "IMAGE_FRAME_ERROR"


def test_image_frame_failure_isolation(tiff_content: bytes) -> None:
    def simulated_frame_processing(
        image: np.ndarray,
        page_number: int,
        config: ProcessingConfig,
        use_preprocessing: bool,
    ) -> PageResult:
        if page_number == 2:
            raise RuntimeError("Simulated frame processing failure")
        return successful_page(page_number, f"PAGE {page_number}")

    with patch(
        "app.document_processing.image_processor.process_image_frame",
        side_effect=simulated_frame_processing,
    ):
        result = process_image("invoice.tiff", tiff_content)
    assert result.status == ProcessingStatus.PARTIAL_SUCCESS
    assert len(result.pages) == 3
    assert result.metrics.successful_units == 2
    assert result.metrics.failed_units == 1
    assert [page.page_number for page in result.pages] == [1, 2, 3]
    assert result.pages[1].errors[0].error_code == "IMAGE_FRAME_ERROR"
    assert result.pages[2].text == "PAGE 3"


def test_preprocessing_fallback_and_optional_preprocessing() -> None:
    image = create_test_image()
    with (
        patch(
            "app.document_processing.image_processor.preprocess_image",
            side_effect=RuntimeError("Simulated preprocessing failure"),
        ) as preprocessing_call,
        patch(
            "app.document_processing.image_processor.extract_ocr_page",
            return_value=successful_page(),
        ) as ocr_call,
    ):
        result = process_image_frame(image)
        preprocessing_call.assert_called_once()
        assert ocr_call.call_args.kwargs["image"] is image
    assert result.status == ProcessingStatus.SUCCESS
    assert any("preprocessing failed" in item.lower() for item in result.warnings)

    with (
        patch(
            "app.document_processing.image_processor.preprocess_image"
        ) as preprocessing_call,
        patch(
            "app.document_processing.image_processor.extract_ocr_page",
            return_value=successful_page(),
        ) as ocr_call,
    ):
        process_image_frame(image, use_preprocessing=False)
        preprocessing_call.assert_not_called()
        assert ocr_call.call_args.kwargs["image"] is image


def test_blank_document_status(tesseract_ready: None) -> None:
    image = Image.new("RGB", (400, 300), "white")
    with BytesIO() as buffer:
        image.save(buffer, format="PNG")
        content = buffer.getvalue()
    result = process_image("blank.png", content, use_preprocessing=False)
    assert result.status == ProcessingStatus.FAILED
    assert result.metadata.page_count == 1
    assert not result.pages[0].text.strip()
    assert result.errors[0].error_code == "NO_TEXT_EXTRACTED"


def test_ocr_partial_success_propagates() -> None:
    page = PageResult(
        page_number=1,
        status=ProcessingStatus.PARTIAL_SUCCESS,
        extraction_method=ExtractionMethod.OCR,
        text="Partial text",
        errors=[
            ProcessingError(
                error_code="OCR_TIMEOUT",
                stage="ocr_confidence",
                message="Tesseract process timeout",
                page_number=1,
            )
        ],
    )
    with patch(
        "app.document_processing.image_processor.extract_ocr_page",
        return_value=page,
    ):
        result = process_image("partial.png", create_test_image_bytes())
    assert result.status == ProcessingStatus.PARTIAL_SUCCESS
    assert result.metrics.partial_units == 1
    assert result.pages[0].text == "Partial text"
    assert result.pages[0].errors[0].error_code == "OCR_TIMEOUT"


def test_frame_decoding_composites_transparency() -> None:
    frame = Image.new("RGBA", (2, 1), (255, 0, 0, 0))
    frame.putpixel((1, 0), (0, 0, 255, 255))
    decoded = decode_image_frame(frame)
    assert decoded.shape == (1, 2, 3)
    assert decoded[0, 0].tolist() == [255, 255, 255]
    assert decoded[0, 1].tolist() == [0, 0, 255]


def test_frame_pixel_limit_precedes_conversion() -> None:
    frame = Image.new("RGB", (20, 20), "white")
    with patch.object(
        ImageOps, "exif_transpose", side_effect=AssertionError("decoded")
    ):
        with pytest.raises(ValueError, match="pixel count"):
            decode_image_frame(
                frame, ProcessingConfig(max_image_pixels=100)
            )


def test_tif_extension_alias(tiff_content: bytes) -> None:
    with patch(
        "app.document_processing.image_processor.extract_ocr_page",
        side_effect=[
            successful_page(number, f"PAGE {number}")
            for number in range(1, 4)
        ],
    ):
        result = process_image(
            "invoice.tif", tiff_content, use_preprocessing=False
        )
    assert result.file_type == "tiff"
    assert [page.page_number for page in result.pages] == [1, 2, 3]
    assert result.status == ProcessingStatus.SUCCESS


def test_frame_exif_orientation_corrected() -> None:
    image = Image.new("RGB", (2, 3), "white")
    exif = Image.Exif()
    exif[274] = 6
    buffer = BytesIO()
    image.save(buffer, format="JPEG", exif=exif)
    with Image.open(BytesIO(buffer.getvalue())) as frame:
        decoded = decode_image_frame(frame)
    assert decoded.shape == (2, 3, 3)
