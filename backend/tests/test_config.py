"""Test the verified centralized configuration contract."""

from dataclasses import FrozenInstanceError
import operator

import pytest

from app.config import DEFAULT_CONFIG, ProcessingConfig


def test_default_configuration() -> None:
    config = ProcessingConfig()

    assert dict(config.supported_formats) == {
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
    assert config.pdf_dpi == 300
    assert config.min_native_text_length == 30
    assert config.ocr_language == "eng"
    assert config.ocr_timeout == 30
    assert config.ocr_engine_mode == 3
    assert config.ocr_page_segmentation_mode == 3
    assert config.max_image_pixels == 25_000_000
    assert config.max_deskew_angle == 15.0
    assert config.csv_encodings == ("utf-8-sig", "utf-16", "cp1252")
    assert config.csv_delimiters == ",;\t|"
    assert config.csv_sample_size == 8192


def test_custom_configuration() -> None:
    config = ProcessingConfig(pdf_dpi=200, ocr_timeout=60)

    assert config.pdf_dpi == 200
    assert config.ocr_timeout == 60


def test_default_configuration_unchanged() -> None:
    ProcessingConfig(pdf_dpi=200, ocr_timeout=60)

    assert DEFAULT_CONFIG.pdf_dpi == 300
    assert DEFAULT_CONFIG.ocr_timeout == 30


def test_immutable_configuration() -> None:
    config = ProcessingConfig()

    with pytest.raises(FrozenInstanceError):
        setattr(config, "pdf_dpi", 600)


def test_readonly_formats() -> None:
    config = ProcessingConfig()

    with pytest.raises(TypeError):
        operator.setitem(config.supported_formats, ".txt", "txt")


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"pdf_dpi": 0}, "PDF DPI must be greater than zero."),
        (
            {"min_native_text_length": -1},
            "Minimum native text length cannot be negative.",
        ),
        ({"ocr_timeout": -10}, "OCR timeout must be greater than zero."),
        ({"ocr_language": ""}, "OCR language cannot be empty."),
        ({"ocr_engine_mode": 5}, "Invalid OCR engine mode."),
        (
            {"ocr_page_segmentation_mode": 20},
            "Invalid OCR page segmentation mode.",
        ),
        (
            {"max_image_pixels": 0},
            "Maximum image pixels must be greater than zero.",
        ),
        ({"max_deskew_angle": -5}, "Deskew angle must be between 0 and 45."),
        ({"csv_sample_size": 0}, "CSV sample size must be greater than zero."),
        ({"csv_encodings": ()}, "CSV encodings cannot be empty."),
        ({"csv_delimiters": ""}, "CSV delimiters cannot be empty."),
    ],
)
def test_invalid_configuration(
    overrides: dict[str, object], message: str
) -> None:
    with pytest.raises(ValueError, match=message.replace(".", r"\.")):
        ProcessingConfig(**overrides)


def test_custom_mapping_protection() -> None:
    formats = {".pdf": "pdf"}
    config = ProcessingConfig(supported_formats=formats)
    formats[".txt"] = "txt"

    assert dict(config.supported_formats) == {".pdf": "pdf"}
