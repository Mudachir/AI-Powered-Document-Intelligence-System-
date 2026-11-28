"""Test image preparation with generated document images."""

from io import BytesIO
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image, ImageOps
import pytest

from app.config import ProcessingConfig
from app.document_processing.preprocessing import (
    apply_threshold,
    convert_to_grayscale,
    decode_image,
    deskew_image,
    estimate_skew_angle,
    preprocess_image,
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


def encode_png(image: np.ndarray) -> bytes:
    buffer = BytesIO()
    Image.fromarray(image).save(buffer, format="PNG")
    return buffer.getvalue()


def test_image_decoding(document_image: np.ndarray) -> None:
    decoded = decode_image(encode_png(document_image))
    assert decoded.shape == document_image.shape
    assert np.array_equal(decoded, document_image)


def test_grayscale_conversion(document_image: np.ndarray) -> None:
    grayscale = convert_to_grayscale(document_image)
    assert grayscale.ndim == 2
    assert grayscale.dtype == np.uint8
    assert grayscale.shape == document_image.shape[:2]


def test_binary_output(document_image: np.ndarray) -> None:
    result = preprocess_image(document_image)
    assert result.ndim == 2
    assert result.dtype == np.uint8
    assert set(np.unique(result)).issubset({0, 255})
    assert np.any(result == 0)
    assert np.any(result == 255)


def test_original_image_preserved(document_image: np.ndarray) -> None:
    original_copy = document_image.copy()
    preprocess_image(document_image)
    assert np.array_equal(document_image, original_copy)


def test_invalid_image() -> None:
    with pytest.raises(ValueError, match="Unable to decode image content"):
        decode_image(b"Invalid image content")


def test_image_size_limit(document_image: np.ndarray) -> None:
    config = ProcessingConfig(max_image_pixels=1000)
    with pytest.raises(ValueError, match="pixel count"):
        preprocess_image(document_image, config)


def test_deskewing() -> None:
    image = np.full((500, 800), 255, dtype=np.uint8)
    for y in range(80, 420, 50):
        cv2.line(image, (100, y), (700, y), 0, 3)
    rotation_matrix = cv2.getRotationMatrix2D((400, 250), 8, 1.0)
    rotated = cv2.warpAffine(
        image,
        rotation_matrix,
        (800, 500),
        flags=cv2.INTER_NEAREST,
        borderValue=255,
    )

    corrected, angle = deskew_image(rotated)
    remaining_angle = estimate_skew_angle(corrected)
    assert abs(angle + 8) < 2.0
    assert abs(remaining_angle) < 2.0
    assert corrected.shape[0] > rotated.shape[0]
    assert corrected.shape[1] > rotated.shape[1]


def test_blank_image() -> None:
    image = np.full((300, 400, 3), 255, dtype=np.uint8)
    result = preprocess_image(image)
    assert result.size > 0
    assert np.all(result == 255)


@pytest.mark.parametrize("shape", [(1, 1, 4), (1, 4)])
def test_hough_line_output_shape_regression(
    shape: tuple[int, ...],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both OpenCV line shapes must unpack after reshaping to (-1, 4)."""
    line = np.array([0, 0, 100, 10], dtype=np.int32).reshape(shape)
    monkeypatch.setattr(cv2, "HoughLinesP", lambda *args, **kwargs: line)
    image = np.full((100, 120), 255, dtype=np.uint8)
    assert estimate_skew_angle(image) == pytest.approx(
        np.degrees(np.arctan2(10, 100))
    )
    assert estimate_skew_angle(
        image,
        ProcessingConfig(max_deskew_angle=3),
    ) == 0.0


def test_empty_image_bytes_and_array() -> None:
    with pytest.raises(ValueError, match="Image content is empty"):
        decode_image(b"")
    with pytest.raises(ValueError, match="Input image is empty"):
        preprocess_image(np.empty((0, 0), dtype=np.uint8))


def test_transparent_png_uses_white_background() -> None:
    rgba = Image.new("RGBA", (2, 1), (255, 0, 0, 0))
    rgba.putpixel((1, 0), (0, 0, 255, 255))
    buffer = BytesIO()
    rgba.save(buffer, format="PNG")

    decoded = decode_image(buffer.getvalue())
    assert decoded.shape == (1, 2, 3)
    assert decoded[0, 0].tolist() == [255, 255, 255]
    assert decoded[0, 1].tolist() == [0, 0, 255]


def test_oversized_decode_rejected_before_full_conversion() -> None:
    image = np.full((20, 20, 3), 255, dtype=np.uint8)
    with patch.object(
        ImageOps,
        "exif_transpose",
        side_effect=AssertionError("conversion started"),
    ):
        with pytest.raises(ValueError, match="pixel count"):
            decode_image(
                encode_png(image),
                ProcessingConfig(max_image_pixels=100),
            )


def test_exif_orientation_corrected() -> None:
    image = Image.new("RGB", (2, 3), "white")
    exif = Image.Exif()
    exif[274] = 6
    buffer = BytesIO()
    image.save(buffer, format="JPEG", exif=exif)
    assert decode_image(buffer.getvalue()).shape == (2, 3, 3)


@pytest.mark.parametrize(
    "image",
    [
        np.zeros((5,), dtype=np.uint8),
        np.zeros((5, 5, 1), dtype=np.uint8),
        np.zeros((5, 5, 4), dtype=np.uint8),
    ],
)
def test_unsupported_image_shapes(image: np.ndarray) -> None:
    with pytest.raises(ValueError, match="Unsupported image"):
        preprocess_image(image)


def test_unsupported_image_data_type() -> None:
    with pytest.raises(ValueError, match="uint8"):
        preprocess_image(np.zeros((5, 5), dtype=np.float32))


def test_small_image_threshold_fallback() -> None:
    image = np.array([[0, 255]], dtype=np.uint8)
    binary = apply_threshold(image)
    assert binary.shape == image.shape
    assert binary.dtype == np.uint8
    assert set(np.unique(binary)).issubset({0, 255})


def test_grayscale_input_is_copied() -> None:
    image = np.zeros((5, 5), dtype=np.uint8)
    grayscale = convert_to_grayscale(image)
    assert np.array_equal(grayscale, image)
    assert not np.shares_memory(grayscale, image)


def test_deskew_configuration_limits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    image = np.full((100, 100), 255, dtype=np.uint8)
    assert estimate_skew_angle(
        image,
        ProcessingConfig(max_deskew_angle=0),
    ) == 0.0
    monkeypatch.setattr(
        "app.document_processing.preprocessing.estimate_skew_angle",
        lambda image, config: 8.0,
    )
    corrected, angle = deskew_image(
        image,
        ProcessingConfig(max_image_pixels=10_000),
    )
    assert angle == 0.0
    assert np.array_equal(corrected, image)
    assert not np.shares_memory(corrected, image)
