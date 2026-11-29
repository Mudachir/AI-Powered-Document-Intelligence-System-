"""Test OCR contracts and failure paths with synthetic images."""

from typing import cast
from unittest.mock import patch

import cv2
import numpy as np
import pytesseract
import pytest

from app.config import ProcessingConfig
from app.document_processing.models import ExtractionMethod, ProcessingStatus
from app.document_processing.ocr_service import (
    build_ocr_config,
    calculate_ocr_confidence,
    extract_ocr_page,
)


@pytest.fixture
def document_image() -> np.ndarray:
    image = np.full((500, 800, 3), 255, dtype=np.uint8)
    cv2.putText(
        image,
        "INVOICE INV-001",
        (50, 80),
        cv2.FONT_HERSHEY_SIMPLEX,
        1.2,
        (0, 0, 0),
        2,
    )
    cv2.putText(
        image,
        "Total: 1250.00",
        (50, 150),
        cv2.FONT_HERSHEY_SIMPLEX,
        1.0,
        (0, 0, 0),
        2,
    )
    return image


@pytest.fixture(scope="module")
def tesseract_ready() -> None:
    try:
        pytesseract.get_tesseract_version()
        languages = pytesseract.get_languages(config="")
    except pytesseract.TesseractNotFoundError:
        pytest.skip("Tesseract executable is unavailable on PATH")
    except pytesseract.TesseractError as error:
        pytest.skip(f"Tesseract language data is unavailable: {error}")
    if "eng" not in languages:
        pytest.skip("Tesseract English language data is unavailable")


def test_ocr_configuration() -> None:
    config = ProcessingConfig(
        ocr_engine_mode=1,
        ocr_page_segmentation_mode=6,
    )
    assert build_ocr_config(config) == "--oem 1 --psm 6"


def test_ocr_confidence_calculation() -> None:
    data = {
        "text": ["INVOICE", "TOTAL", "", "1250", "invalid"],
        "conf": [95, 85, 100, 90, -1],
    }
    assert calculate_ocr_confidence(data) == 90.0
    assert calculate_ocr_confidence(
        {"text": [""], "conf": [-1]}
    ) is None


def test_real_ocr_extraction(
    document_image: np.ndarray,
    tesseract_ready: None,
) -> None:
    result = extract_ocr_page(document_image, page_number=2)
    assert result.status == ProcessingStatus.SUCCESS
    assert result.extraction_method == ExtractionMethod.OCR
    assert result.page_number == 2
    assert "INVOICE" in result.text.upper()
    assert "INV-001" in result.text.upper()
    assert "1250.00" in result.text
    assert result.ocr_confidence is not None
    assert 0 <= result.ocr_confidence <= 100
    assert result.processing_time_seconds > 0
    assert not result.errors


def test_blank_image_ocr(tesseract_ready: None) -> None:
    image = np.full((500, 800), 255, dtype=np.uint8)
    result = extract_ocr_page(image)
    assert result.status == ProcessingStatus.SUCCESS
    assert not result.text.strip()
    assert result.ocr_confidence is None
    assert result.warnings
    assert not result.errors


def test_invalid_ocr_image() -> None:
    result = extract_ocr_page(np.array([], dtype=np.uint8))
    assert result.status == ProcessingStatus.FAILED
    assert result.extraction_method == ExtractionMethod.NONE
    assert result.errors[0].error_code == "INVALID_OCR_IMAGE"
    assert result.errors[0].stage == "ocr_validation"
    assert not result.errors[0].recoverable


def test_ocr_timeout(document_image: np.ndarray) -> None:
    with patch(
        "pytesseract.image_to_string",
        side_effect=RuntimeError("Tesseract process timeout"),
    ):
        result = extract_ocr_page(document_image)
    assert result.status == ProcessingStatus.FAILED
    assert result.errors[0].error_code == "OCR_TIMEOUT"


def test_missing_ocr_engine(document_image: np.ndarray) -> None:
    with patch(
        "pytesseract.image_to_string",
        side_effect=pytesseract.TesseractNotFoundError(),
    ):
        result = extract_ocr_page(document_image)
    assert result.status == ProcessingStatus.FAILED
    assert result.errors[0].error_code == "OCR_ENGINE_NOT_FOUND"


def test_ocr_partial_success(document_image: np.ndarray) -> None:
    expected_text = "INVOICE INV-001\n"
    with (
        patch("pytesseract.image_to_string", return_value=expected_text),
        patch(
            "pytesseract.image_to_data",
            side_effect=RuntimeError("Tesseract process timeout"),
        ),
    ):
        result = extract_ocr_page(document_image)
    assert result.status == ProcessingStatus.PARTIAL_SUCCESS
    assert result.extraction_method == ExtractionMethod.OCR
    assert result.text == expected_text
    assert result.ocr_confidence is None
    assert result.errors[0].error_code == "OCR_TIMEOUT"
    assert result.errors[0].stage == "ocr_confidence"


@pytest.mark.parametrize(
    "image",
    [
        None,
        np.array([], dtype=np.uint8),
        np.zeros((10, 10), dtype=np.float32),
        np.zeros((10, 10, 4), dtype=np.uint8),
    ],
)
def test_invalid_inputs_rejected_before_engine(image: object) -> None:
    with patch("pytesseract.image_to_string") as ocr_call:
        result = extract_ocr_page(cast(np.ndarray, image))
    assert result.status == ProcessingStatus.FAILED
    assert result.errors[0].error_code == "INVALID_OCR_IMAGE"
    ocr_call.assert_not_called()


def test_image_pixel_limit(document_image: np.ndarray) -> None:
    with patch("pytesseract.image_to_string") as ocr_call:
        result = extract_ocr_page(
            document_image,
            config=ProcessingConfig(max_image_pixels=1000),
        )
    assert result.errors[0].error_code == "INVALID_OCR_IMAGE"
    assert "pixel count" in result.errors[0].message
    ocr_call.assert_not_called()


def test_custom_settings_and_grayscale_input() -> None:
    image = np.full((20, 30), 255, dtype=np.uint8)
    config = ProcessingConfig(
        ocr_language="eng",
        ocr_timeout=5,
        ocr_engine_mode=1,
        ocr_page_segmentation_mode=6,
    )
    data = {"text": ["INVOICE"], "conf": [92]}
    with (
        patch(
            "pytesseract.image_to_string",
            return_value="INVOICE\n",
        ) as text_call,
        patch(
            "pytesseract.image_to_data",
            return_value=data,
        ) as data_call,
    ):
        result = extract_ocr_page(image, config=config)
    assert result.status == ProcessingStatus.SUCCESS
    assert result.ocr_confidence == 92.0
    assert text_call.call_args.kwargs["lang"] == "eng"
    assert text_call.call_args.kwargs["config"] == "--oem 1 --psm 6"
    assert text_call.call_args.kwargs["timeout"] == 5
    assert data_call.call_args.kwargs["timeout"] <= 5
    assert data_call.call_args.kwargs["timeout"] > 0


def test_confidence_unavailable_warning(document_image: np.ndarray) -> None:
    with (
        patch("pytesseract.image_to_string", return_value="RAW TEXT\n"),
        patch(
            "pytesseract.image_to_data",
            return_value={"text": ["RAW"], "conf": [-1]},
        ),
    ):
        result = extract_ocr_page(document_image)
    assert result.status == ProcessingStatus.SUCCESS
    assert result.text == "RAW TEXT\n"
    assert result.ocr_confidence is None
    assert result.warnings == ["OCR confidence is unavailable."]


def test_ocr_engine_error(document_image: np.ndarray) -> None:
    with patch(
        "pytesseract.image_to_string",
        side_effect=pytesseract.TesseractError(1, "Engine failed"),
    ):
        result = extract_ocr_page(document_image)
    assert result.status == ProcessingStatus.FAILED
    assert result.errors[0].error_code == "OCR_ENGINE_ERROR"


def test_invalid_page_number_raises(document_image: np.ndarray) -> None:
    with pytest.raises(ValueError, match="Page number"):
        extract_ocr_page(document_image, page_number=0)
