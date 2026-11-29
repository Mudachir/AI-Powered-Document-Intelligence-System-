"""Page-level OCR using configured Tesseract settings."""

from time import perf_counter

import numpy as np
import pytesseract

from app.config import DEFAULT_CONFIG, ProcessingConfig

from .models import (
    ExtractionMethod,
    PageResult,
    ProcessingError,
    ProcessingStatus,
)


def build_ocr_config(
    config: ProcessingConfig = DEFAULT_CONFIG,
) -> str:
    """Build Tesseract command-line configuration."""
    return (
        f"--oem {config.ocr_engine_mode} "
        f"--psm {config.ocr_page_segmentation_mode}"
    )


def calculate_ocr_confidence(
    ocr_data: dict[str, list[str | int | float]],
) -> float | None:
    """Return the mean of valid confidence scores for recognized words."""
    valid_confidences: list[float] = []
    for text, confidence in zip(ocr_data["text"], ocr_data["conf"]):
        if not str(text).strip():
            continue
        score = float(confidence)
        if 0 <= score <= 100:
            valid_confidences.append(score)

    if not valid_confidences:
        return None
    return round(sum(valid_confidences) / len(valid_confidences), 2)


def extract_ocr_page(
    image: np.ndarray,
    page_number: int = 1,
    config: ProcessingConfig = DEFAULT_CONFIG,
) -> PageResult:
    """Extract raw text and word-level confidence from a document image."""
    if page_number < 1:
        raise ValueError("Page number must be greater than zero.")

    start_time = perf_counter()
    text = ""
    confidence: float | None = None
    warnings: list[str] = []
    errors: list[ProcessingError] = []
    status = ProcessingStatus.SUCCESS
    extraction_method = ExtractionMethod.NONE
    stage = "ocr_validation"

    try:
        if not isinstance(image, np.ndarray):
            raise ValueError("Input must be a NumPy array.")
        if image.size == 0:
            raise ValueError("Input image is empty.")
        if image.dtype != np.uint8:
            raise ValueError("Image must use uint8 pixel values.")
        if image.ndim not in (2, 3):
            raise ValueError("Unsupported image dimensions.")
        if image.ndim == 3 and image.shape[2] != 3:
            raise ValueError("Expected an RGB or grayscale image.")

        height, width = image.shape[:2]
        if height * width > config.max_image_pixels:
            raise ValueError(
                "Image exceeds the maximum allowed pixel count."
            )

        ocr_config = build_ocr_config(config)
        stage = "ocr_text_extraction"
        text = pytesseract.image_to_string(
            image,
            lang=config.ocr_language,
            config=ocr_config,
            timeout=config.ocr_timeout,
        )
        extraction_method = ExtractionMethod.OCR

        if not text.strip():
            warnings.append("No text recognized by OCR.")
        else:
            stage = "ocr_confidence"
            remaining_time = config.ocr_timeout - (
                perf_counter() - start_time
            )
            if remaining_time <= 0:
                raise RuntimeError("Tesseract process timeout")

            ocr_data = pytesseract.image_to_data(
                image,
                lang=config.ocr_language,
                config=ocr_config,
                output_type=pytesseract.Output.DICT,
                timeout=remaining_time,
            )
            confidence = calculate_ocr_confidence(ocr_data)
            if confidence is None:
                warnings.append("OCR confidence is unavailable.")

    except (ValueError, TypeError, KeyError, RuntimeError, OSError) as error:
        if stage == "ocr_validation":
            error_code = "INVALID_OCR_IMAGE"
        elif isinstance(error, pytesseract.TesseractNotFoundError):
            error_code = "OCR_ENGINE_NOT_FOUND"
        elif isinstance(error, pytesseract.TesseractError):
            error_code = "OCR_ENGINE_ERROR"
        elif (
            isinstance(error, RuntimeError)
            and "timeout" in str(error).lower()
        ):
            error_code = "OCR_TIMEOUT"
        else:
            error_code = "OCR_PROCESSING_ERROR"

        if text.strip():
            status = ProcessingStatus.PARTIAL_SUCCESS
            extraction_method = ExtractionMethod.OCR
        else:
            status = ProcessingStatus.FAILED
            extraction_method = ExtractionMethod.NONE

        errors.append(
            ProcessingError(
                error_code=error_code,
                stage=stage,
                message=str(error),
                page_number=page_number,
                recoverable=error_code != "INVALID_OCR_IMAGE",
            )
        )

    return PageResult(
        page_number=page_number,
        status=status,
        extraction_method=extraction_method,
        text=text,
        ocr_confidence=confidence,
        processing_time_seconds=perf_counter() - start_time,
        warnings=warnings,
        errors=errors,
    )
