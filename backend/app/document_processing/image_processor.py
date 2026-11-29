"""Process image documents and TIFF frames into normalized OCR results."""

from io import BytesIO
from pathlib import Path
from time import perf_counter
from uuid import uuid4

import numpy as np
from PIL import Image, ImageOps

from app.config import DEFAULT_CONFIG, ProcessingConfig

from .models import (
    DocumentMetadata,
    DocumentResult,
    ExtractionMethod,
    PageResult,
    ProcessingError,
    ProcessingMetrics,
    ProcessingStatus,
)
from .ocr_service import extract_ocr_page
from .preprocessing import decode_image, preprocess_image


def decode_image_frame(
    image: Image.Image,
    config: ProcessingConfig = DEFAULT_CONFIG,
) -> np.ndarray:
    """Decode a selected image frame into validated RGB pixels."""
    width, height = image.size
    if width <= 0 or height <= 0:
        raise ValueError("Invalid image frame dimensions.")
    if width * height > config.max_image_pixels:
        raise ValueError(
            "Image frame exceeds the maximum allowed pixel count."
        )

    corrected = ImageOps.exif_transpose(image)
    rgba_image = corrected.convert("RGBA")
    background = Image.new("RGBA", rgba_image.size, "white")
    composited = Image.alpha_composite(background, rgba_image)
    return np.array(composited.convert("RGB"))


def process_image_frame(
    image: np.ndarray,
    page_number: int = 1,
    config: ProcessingConfig = DEFAULT_CONFIG,
    use_preprocessing: bool = True,
) -> PageResult:
    """Preprocess and extract raw text from one image frame."""
    start_time = perf_counter()
    warnings: list[str] = []
    ocr_image = image

    if use_preprocessing:
        try:
            ocr_image = preprocess_image(image, config)
        except Exception as error:
            warnings.append(
                "Image preprocessing failed. "
                "OCR attempted using the original image. "
                f"Reason: {type(error).__name__}"
            )
            ocr_image = image

    result = extract_ocr_page(
        image=ocr_image,
        page_number=page_number,
        config=config,
    )
    result.warnings = warnings + result.warnings
    result.processing_time_seconds = perf_counter() - start_time
    return result


def process_image(
    filename: str,
    content: bytes,
    config: ProcessingConfig = DEFAULT_CONFIG,
    document_id: str | None = None,
    use_preprocessing: bool = True,
) -> DocumentResult:
    """Process an image document while preserving each frame result."""
    start_time = perf_counter()
    pages: list[PageResult] = []
    errors: list[ProcessingError] = []
    warnings: list[str] = []

    extension = Path(filename).suffix.lower()
    file_type = config.supported_formats.get(extension)
    supported_image_formats = {"jpeg", "png", "tiff"}
    metadata = DocumentMetadata(file_size_bytes=len(content))

    if not content:
        errors.append(
            ProcessingError(
                error_code="EMPTY_FILE",
                stage="image_processing",
                message="The image file is empty.",
            )
        )
    elif file_type not in supported_image_formats:
        errors.append(
            ProcessingError(
                error_code="UNSUPPORTED_IMAGE_FORMAT",
                stage="image_processing",
                message="Unsupported image file format.",
            )
        )
    else:
        try:
            with Image.open(BytesIO(content)) as image:
                actual_format = (image.format or "").lower()
                if actual_format != file_type:
                    errors.append(
                        ProcessingError(
                            error_code="IMAGE_FORMAT_MISMATCH",
                            stage="image_processing",
                            message=(
                                f"Expected {file_type}, "
                                f"but detected {actual_format}."
                            ),
                        )
                    )
                else:
                    frame_count = (
                        image.n_frames if file_type == "tiff" else 1
                    )
                    metadata.page_count = frame_count

                    for frame_index in range(frame_count):
                        page_start_time = perf_counter()
                        page_number = frame_index + 1
                        try:
                            if file_type == "tiff":
                                image.seek(frame_index)
                                decoded = decode_image_frame(image, config)
                            else:
                                decoded = decode_image(content, config)

                            page_result = process_image_frame(
                                image=decoded,
                                page_number=page_number,
                                config=config,
                                use_preprocessing=use_preprocessing,
                            )
                            page_result.processing_time_seconds = (
                                perf_counter() - page_start_time
                            )
                        except Exception as error:
                            page_result = PageResult(
                                page_number=page_number,
                                status=ProcessingStatus.FAILED,
                                extraction_method=ExtractionMethod.NONE,
                                processing_time_seconds=(
                                    perf_counter() - page_start_time
                                ),
                                errors=[
                                    ProcessingError(
                                        error_code="IMAGE_FRAME_ERROR",
                                        stage="image_processing",
                                        message=(
                                            "Unable to process image frame: "
                                            f"{type(error).__name__}: {error}"
                                        ),
                                        page_number=page_number,
                                        recoverable=True,
                                    )
                                ],
                            )
                        pages.append(page_result)
        except Exception as error:
            errors.append(
                ProcessingError(
                    error_code="IMAGE_PROCESSING_ERROR",
                    stage="image_processing",
                    message=(
                        "Unable to open or process image: "
                        f"{type(error).__name__}: {error}"
                    ),
                )
            )

    successful_units = sum(
        page.status == ProcessingStatus.SUCCESS for page in pages
    )
    partial_units = sum(
        page.status == ProcessingStatus.PARTIAL_SUCCESS for page in pages
    )
    failed_units = sum(
        page.status == ProcessingStatus.FAILED for page in pages
    )
    has_usable_text = any(page.text.strip() for page in pages)

    if not has_usable_text:
        status = ProcessingStatus.FAILED
        if pages:
            errors.append(
                ProcessingError(
                    error_code="NO_TEXT_EXTRACTED",
                    stage="image_processing",
                    message=(
                        "No usable text was recovered "
                        "from the image document."
                    ),
                )
            )
    elif failed_units or partial_units or errors:
        status = ProcessingStatus.PARTIAL_SUCCESS
    else:
        status = ProcessingStatus.SUCCESS

    return DocumentResult(
        document_id=document_id or str(uuid4()),
        filename=filename,
        file_type=file_type,
        status=status,
        metadata=metadata,
        pages=pages,
        metrics=ProcessingMetrics(
            processing_time_seconds=perf_counter() - start_time,
            successful_units=successful_units,
            partial_units=partial_units,
            failed_units=failed_units,
        ),
        warnings=warnings,
        errors=errors,
    )
