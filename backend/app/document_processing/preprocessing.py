"""Prepare document images for future OCR without changing the source."""

from io import BytesIO

import cv2
import numpy as np
from PIL import Image, ImageOps

from app.config import DEFAULT_CONFIG, ProcessingConfig


def decode_image(
    content: bytes,
    config: ProcessingConfig = DEFAULT_CONFIG,
) -> np.ndarray:
    """Decode validated image bytes into an RGB array."""
    if not content:
        raise ValueError("Image content is empty.")

    try:
        with Image.open(BytesIO(content)) as image:
            width, height = image.size
            if width * height > config.max_image_pixels:
                raise ValueError(
                    "Image exceeds the maximum allowed pixel count."
                )

            image = ImageOps.exif_transpose(image)
            rgba_image = image.convert("RGBA")
            background = Image.new("RGBA", rgba_image.size, "white")
            background = Image.alpha_composite(background, rgba_image)
            return np.array(background.convert("RGB"))
    except ValueError:
        raise
    except (OSError, Image.DecompressionBombError) as error:
        raise ValueError("Unable to decode image content.") from error


def convert_to_grayscale(image: np.ndarray) -> np.ndarray:
    """Convert RGB to grayscale or copy an existing grayscale image."""
    if image.ndim == 2:
        return image.copy()
    if image.ndim == 3 and image.shape[2] == 3:
        return cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
    raise ValueError("Unsupported image shape.")


def reduce_noise(image: np.ndarray) -> np.ndarray:
    """Reduce small noise using a median filter."""
    return cv2.medianBlur(image, 3)


def enhance_contrast(image: np.ndarray) -> np.ndarray:
    """Enhance local contrast using CLAHE."""
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    return clahe.apply(image)


def apply_threshold(image: np.ndarray) -> np.ndarray:
    """Produce a binary image using adaptive or small-image thresholding."""
    minimum_dimension = min(image.shape[:2])
    block_size = min(31, minimum_dimension)
    if block_size % 2 == 0:
        block_size -= 1

    if block_size < 3:
        _, binary_image = cv2.threshold(
            image,
            0,
            255,
            cv2.THRESH_BINARY + cv2.THRESH_OTSU,
        )
        return binary_image

    return cv2.adaptiveThreshold(
        image,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY,
        block_size,
        10,
    )


def estimate_skew_angle(
    image: np.ndarray,
    config: ProcessingConfig = DEFAULT_CONFIG,
) -> float:
    """Estimate minor skew from horizontal line angles."""
    if config.max_deskew_angle == 0:
        return 0.0

    edges = cv2.Canny(image, 50, 150, apertureSize=3)
    width = image.shape[1]
    lines = cv2.HoughLinesP(
        edges,
        rho=1,
        theta=np.pi / 180,
        threshold=50,
        minLineLength=max(20, width // 10),
        maxLineGap=15,
    )
    if lines is None or lines.size == 0:
        return 0.0

    lines = lines.reshape(-1, 4)
    angles: list[float] = []
    for x1, y1, x2, y2 in lines:
        angle = np.degrees(
            np.arctan2(
                float(y2) - float(y1),
                float(x2) - float(x1),
            )
        )
        angle = (angle + 90) % 180 - 90
        if abs(angle) <= config.max_deskew_angle:
            angles.append(angle)

    if not angles:
        return 0.0
    return float(np.median(angles))


def deskew_image(
    image: np.ndarray,
    config: ProcessingConfig = DEFAULT_CONFIG,
) -> tuple[np.ndarray, float]:
    """Correct minor skew on an expanded white canvas."""
    angle = estimate_skew_angle(image, config)
    if abs(angle) < 0.3:
        return image.copy(), 0.0

    height, width = image.shape[:2]
    center = (width / 2, height / 2)
    rotation_matrix = cv2.getRotationMatrix2D(center, angle, 1.0)
    cosine = abs(rotation_matrix[0, 0])
    sine = abs(rotation_matrix[0, 1])
    new_width = int(np.ceil(height * sine + width * cosine))
    new_height = int(np.ceil(height * cosine + width * sine))

    if new_width * new_height > config.max_image_pixels:
        return image.copy(), 0.0

    rotation_matrix[0, 2] += new_width / 2 - center[0]
    rotation_matrix[1, 2] += new_height / 2 - center[1]
    corrected_image = cv2.warpAffine(
        image,
        rotation_matrix,
        (new_width, new_height),
        flags=cv2.INTER_NEAREST,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=255,
    )
    return corrected_image, angle


def preprocess_image(
    image: np.ndarray,
    config: ProcessingConfig = DEFAULT_CONFIG,
) -> np.ndarray:
    """Prepare an RGB or grayscale image for later OCR."""
    if not isinstance(image, np.ndarray):
        raise ValueError("Input must be a NumPy array.")
    if image.size == 0:
        raise ValueError("Input image is empty.")
    if image.dtype != np.uint8:
        raise ValueError("Image must use uint8 pixel values.")
    if image.ndim not in (2, 3):
        raise ValueError("Unsupported image dimensions.")

    height, width = image.shape[:2]
    if height * width > config.max_image_pixels:
        raise ValueError("Image exceeds the maximum allowed pixel count.")

    grayscale = convert_to_grayscale(image)
    denoised = reduce_noise(grayscale)
    enhanced = enhance_contrast(denoised)
    binary = apply_threshold(enhanced)
    corrected, _ = deskew_image(binary, config)
    return corrected
