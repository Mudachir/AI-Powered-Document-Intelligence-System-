"""Centralized settings for document processing."""

from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Mapping
import os

from dotenv import dotenv_values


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


def gemini_api_key() -> str | None:
    """Use the environment first, then the repository-root local .env file."""
    if "GEMINI_API_KEY" in os.environ:
        return os.environ["GEMINI_API_KEY"]
    env_file = Path(__file__).resolve().parents[2] / ".env"
    return dotenv_values(env_file, interpolate=False).get("GEMINI_API_KEY")


@dataclass(frozen=True)
class APIConfig:
    """Limits for future API operations; the temporary parent must exist."""

    max_files_per_upload: int = 10
    max_file_size: int = 100 * 1024 * 1024
    max_total_upload_size: int = 250 * 1024 * 1024
    max_queued_batch_jobs: int = 10
    max_concurrent_processing_workers: int = 1
    default_search_page_size: int = 20
    max_search_page_size: int = 100
    temporary_storage_directory: Path | None = None

    def __post_init__(self) -> None:
        """Reject invalid limits and contradictory size or pagination settings."""
        names = (
            "max_files_per_upload", "max_file_size", "max_total_upload_size",
            "max_queued_batch_jobs", "max_concurrent_processing_workers",
            "default_search_page_size", "max_search_page_size",
        )
        for name in names:
            value = getattr(self, name)
            if type(value) is not int or value <= 0:
                raise ValueError(f"{name} must be a positive integer.")
        if self.max_file_size > self.max_total_upload_size:
            raise ValueError("Maximum file size exceeds total upload limit.")
        if self.default_search_page_size > self.max_search_page_size:
            raise ValueError("Default search page size exceeds maximum.")
        if self.temporary_storage_directory is not None:
            object.__setattr__(
                self, "temporary_storage_directory", Path(self.temporary_storage_directory)
            )
