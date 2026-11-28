"""Centralized settings for document processing."""

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping


@dataclass(frozen=True)
class ProcessingConfig:
    """Immutable settings for document processing components."""

    supported_formats: Mapping[str, str] = field(
        default_factory=lambda: {
            ".pdf": "pdf",
            ".jpg": "jpeg",
            ".jpeg": "jpeg",
            ".png": "png",
            ".tif": "tiff",
            ".tiff": "tiff",
            ".xlsx": "xlsx",
            ".xls": "xls",
            ".csv": "csv",
        }
    )

    pdf_dpi: int = 300
    min_native_text_length: int = 30

    ocr_language: str = "eng"
    ocr_timeout: int = 30
    ocr_engine_mode: int = 3
    ocr_page_segmentation_mode: int = 3

    max_image_pixels: int = 25_000_000
    max_deskew_angle: float = 15.0

    csv_encodings: tuple[str, ...] = ("utf-8-sig", "utf-16", "cp1252")
    csv_delimiters: str = ",;\t|"
    csv_sample_size: int = 8192

    def __post_init__(self) -> None:
        """Validate values and protect the supported-format mapping."""
        if self.pdf_dpi <= 0:
            raise ValueError("PDF DPI must be greater than zero.")

        if self.min_native_text_length < 0:
            raise ValueError("Minimum native text length cannot be negative.")

        if self.ocr_timeout <= 0:
            raise ValueError("OCR timeout must be greater than zero.")

        if not self.ocr_language.strip():
            raise ValueError("OCR language cannot be empty.")

        if self.ocr_engine_mode not in range(4):
            raise ValueError("Invalid OCR engine mode.")

        if self.ocr_page_segmentation_mode not in range(14):
            raise ValueError("Invalid OCR page segmentation mode.")

        if self.max_image_pixels <= 0:
            raise ValueError("Maximum image pixels must be greater than zero.")

        if not 0 <= self.max_deskew_angle <= 45:
            raise ValueError("Deskew angle must be between 0 and 45.")

        if self.csv_sample_size <= 0:
            raise ValueError("CSV sample size must be greater than zero.")

        if not self.csv_encodings:
            raise ValueError("CSV encodings cannot be empty.")

        if not self.csv_delimiters:
            raise ValueError("CSV delimiters cannot be empty.")

        object.__setattr__(
            self,
            "supported_formats",
            MappingProxyType(dict(self.supported_formats)),
        )


DEFAULT_CONFIG = ProcessingConfig()
