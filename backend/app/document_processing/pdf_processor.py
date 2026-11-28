"""Native text extraction for digital PDFs."""

from time import perf_counter
from uuid import uuid4

import pymupdf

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


def process_pdf(
    filename: str,
    content: bytes,
    config: ProcessingConfig = DEFAULT_CONFIG,
    document_id: str | None = None,
) -> DocumentResult:
    """Process a PDF one page at a time using native extraction."""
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
                            page_result = extract_native_pdf_page(page, config)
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
                    message="No usable native text was recovered.",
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
