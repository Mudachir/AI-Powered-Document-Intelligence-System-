"""Native and OCR text extraction for digital, scanned, and mixed PDFs."""

from time import perf_counter
from uuid import uuid4

import pymupdf
import numpy as np

from app.config import DEFAULT_CONFIG, ProcessingConfig

from .image_processor import process_image_frame
from .models import (
    DocumentMetadata,
    DocumentResult,
    ExtractionMethod,
    PageResult,
    ProcessingError,
    ProcessingMetrics,
    ProcessingStatus,
)


def extract_native_pdf_page(
    page: pymupdf.Page,
    config: ProcessingConfig = DEFAULT_CONFIG,
) -> PageResult:
    """Extract native text and flag a page that may require OCR."""
    start_time = perf_counter()
    page_number = page.number + 1
    text = page.get_text("text")

    warnings: list[str] = []
    errors: list[ProcessingError] = []
    status = ProcessingStatus.SUCCESS
    extraction_method = ExtractionMethod.NATIVE

    if len(text.strip()) < config.min_native_text_length:
        has_images = bool(page.get_image_info())
        has_drawings = bool(page.get_drawings()) if not text.strip() else False

        if has_images or has_drawings:
            warnings.append("Potential OCR candidate.")
            errors.append(
                ProcessingError(
                    error_code="OCR_REQUIRED",
                    stage="pdf_processing",
                    message="The page may contain content requiring OCR.",
                    page_number=page_number,
                    recoverable=True,
                )
            )
            status = (
                ProcessingStatus.PARTIAL_SUCCESS
                if text.strip()
                else ProcessingStatus.FAILED
            )
            if not text.strip():
                extraction_method = ExtractionMethod.NONE
        elif not text.strip():
            warnings.append("Blank page or no detectable page content.")
            extraction_method = ExtractionMethod.NONE

    return PageResult(
        page_number=page_number,
        status=status,
        extraction_method=extraction_method,
        text=text,
        ocr_confidence=None,
        processing_time_seconds=perf_counter() - start_time,
        warnings=warnings,
        errors=errors,
    )


def render_pdf_page(
    page: pymupdf.Page,
    config: ProcessingConfig = DEFAULT_CONFIG,
) -> np.ndarray:
    """Render one PDF page to RGB after checking its pixel budget."""
    zoom = config.pdf_dpi / 72
    matrix = pymupdf.Matrix(zoom, zoom)
    bounds = (page.rect * matrix).irect
    width = bounds.width
    height = bounds.height

    if width <= 0 or height <= 0:
        raise ValueError("Invalid PDF page dimensions.")
    if width * height > config.max_image_pixels:
        raise ValueError(
            "Rendered PDF page exceeds the maximum allowed image pixel count."
        )

    pixmap = page.get_pixmap(
        matrix=matrix,
        colorspace=pymupdf.csRGB,
        alpha=False,
    )
    if pixmap.width * pixmap.height > config.max_image_pixels:
        raise ValueError("Rendered image exceeds the pixel limit.")

    image = np.frombuffer(pixmap.samples, dtype=np.uint8).reshape(
        pixmap.height,
        pixmap.width,
        3,
    )
    return image.copy()


def requires_pdf_ocr(
    page: pymupdf.Page,
    native_result: PageResult,
) -> bool:
    """Identify pages with an OCR candidate or displayed raster image."""
    if any(
        error.error_code == "OCR_REQUIRED"
        for error in native_result.errors
    ):
        return True
    return bool(page.get_image_info())


def process_pdf_page(
    page: pymupdf.Page,
    config: ProcessingConfig = DEFAULT_CONFIG,
    use_preprocessing: bool = True,
) -> PageResult:
    """Extract and combine native and OCR text from one PDF page."""
    start_time = perf_counter()
    native_result = extract_native_pdf_page(page, config)

    if not requires_pdf_ocr(page, native_result):
        native_result.processing_time_seconds = perf_counter() - start_time
        return native_result

    warnings = [
        warning
        for warning in native_result.warnings
        if warning != "Potential OCR candidate."
    ]
    errors = [
        error
        for error in native_result.errors
        if error.error_code != "OCR_REQUIRED"
    ]

    try:
        rendered_image = render_pdf_page(page, config)
        ocr_result = process_image_frame(
            image=rendered_image,
            page_number=native_result.page_number,
            config=config,
            use_preprocessing=use_preprocessing,
        )
    except Exception as error:
        ocr_result = PageResult(
            page_number=native_result.page_number,
            status=ProcessingStatus.FAILED,
            extraction_method=ExtractionMethod.NONE,
            errors=[
                ProcessingError(
                    error_code="PDF_OCR_ERROR",
                    stage="pdf_ocr",
                    message=f"{type(error).__name__}: {error}",
                    page_number=native_result.page_number,
                    recoverable=True,
                )
            ],
        )

    warnings.extend(ocr_result.warnings)
    errors.extend(ocr_result.errors)
    native_text = native_result.text
    ocr_text = ocr_result.text
    has_native_text = bool(native_text.strip())
    has_ocr_text = bool(ocr_text.strip())
    confidence = None

    if has_native_text and has_ocr_text:
        text = native_text + "\n\n" + ocr_text
        extraction_method = ExtractionMethod.MIXED
        confidence = ocr_result.ocr_confidence
        warnings.append(
            "Native and full-page OCR text were combined. "
            "Repeated content may be present."
        )
        status = (
            ProcessingStatus.PARTIAL_SUCCESS
            if ocr_result.status != ProcessingStatus.SUCCESS or errors
            else ProcessingStatus.SUCCESS
        )
    elif has_ocr_text:
        text = ocr_text
        extraction_method = ExtractionMethod.OCR
        confidence = ocr_result.ocr_confidence
        status = (
            ProcessingStatus.PARTIAL_SUCCESS
            if ocr_result.status != ProcessingStatus.SUCCESS or errors
            else ProcessingStatus.SUCCESS
        )
    elif has_native_text:
        text = native_text
        extraction_method = ExtractionMethod.NATIVE
        if ocr_result.status == ProcessingStatus.SUCCESS:
            status = (
                ProcessingStatus.PARTIAL_SUCCESS
                if errors
                else ProcessingStatus.SUCCESS
            )
            warnings.append("OCR produced no additional text.")
        else:
            status = ProcessingStatus.PARTIAL_SUCCESS
            warnings.append(
                "OCR was unsuccessful. Native text was preserved."
            )
    else:
        text = ""
        status = ProcessingStatus.FAILED
        extraction_method = ocr_result.extraction_method
        errors.append(
            ProcessingError(
                error_code="NO_PAGE_TEXT_EXTRACTED",
                stage="pdf_ocr",
                message="No usable text was recovered from the page.",
                page_number=native_result.page_number,
                recoverable=True,
            )
        )

    return PageResult(
        page_number=native_result.page_number,
        status=status,
        extraction_method=extraction_method,
        text=text,
        ocr_confidence=confidence,
        processing_time_seconds=perf_counter() - start_time,
        warnings=warnings,
        errors=errors,
    )


def process_pdf(
    filename: str,
    content: bytes,
    config: ProcessingConfig = DEFAULT_CONFIG,
    document_id: str | None = None,
    use_preprocessing: bool = True,
) -> DocumentResult:
    """Process digital, scanned, and mixed PDF pages sequentially."""
    start_time = perf_counter()
    pages: list[PageResult] = []
    errors: list[ProcessingError] = []
    warnings: list[str] = []
    metadata = DocumentMetadata(file_size_bytes=len(content))

    if not content:
        errors.append(
            ProcessingError(
                error_code="EMPTY_FILE",
                stage="pdf_processing",
                message="The PDF file is empty.",
            )
        )
    else:
        try:
            with pymupdf.open(stream=content, filetype="pdf") as pdf:
                if not pdf.is_pdf:
                    errors.append(
                        ProcessingError(
                            error_code="INVALID_PDF",
                            stage="pdf_processing",
                            message="The input is not a PDF document.",
                        )
                    )
                elif pdf.needs_pass:
                    errors.append(
                        ProcessingError(
                            error_code="PASSWORD_REQUIRED",
                            stage="pdf_processing",
                            message="The PDF is password protected.",
                        )
                    )
                else:
                    metadata.page_count = pdf.page_count
                    if pdf.is_repaired:
                        warnings.append(
                            "PyMuPDF repaired the PDF while opening it."
                        )
                    if pdf.page_count == 0:
                        errors.append(
                            ProcessingError(
                                error_code="EMPTY_DOCUMENT",
                                stage="pdf_processing",
                                message="The PDF contains no pages.",
                            )
                        )

                    for page_index in range(pdf.page_count):
                        page_start_time = perf_counter()
                        try:
                            page = pdf.load_page(page_index)
                            page_result = process_pdf_page(
                                page=page,
                                config=config,
                                use_preprocessing=use_preprocessing,
                            )
                        except Exception as error:
                            page_result = PageResult(
                                page_number=page_index + 1,
                                status=ProcessingStatus.FAILED,
                                extraction_method=ExtractionMethod.NONE,
                                processing_time_seconds=(
                                    perf_counter() - page_start_time
                                ),
                                errors=[
                                    ProcessingError(
                                        error_code="PDF_PAGE_ERROR",
                                        stage="pdf_processing",
                                        message=(
                                            "Unable to extract page: "
                                            f"{type(error).__name__}"
                                        ),
                                        page_number=page_index + 1,
                                        recoverable=True,
                                    )
                                ],
                            )
                        pages.append(page_result)
        except Exception as error:
            errors.append(
                ProcessingError(
                    error_code="PDF_PROCESSING_ERROR",
                    stage="pdf_processing",
                    message=(
                        "Unable to process PDF: "
                        f"{type(error).__name__}"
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
                    stage="pdf_processing",
                    message="No usable text was recovered from the PDF.",
                )
            )
    elif failed_units or partial_units or errors:
        status = ProcessingStatus.PARTIAL_SUCCESS
    else:
        status = ProcessingStatus.SUCCESS

    return DocumentResult(
        document_id=document_id or str(uuid4()),
        filename=filename,
        file_type="pdf",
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
