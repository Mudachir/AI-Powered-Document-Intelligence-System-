"""Synchronous Gemini requests with measured usage and safe errors."""

from dataclasses import dataclass
import os
from time import perf_counter
from typing import Any

from google import genai
from google.genai import errors, types

from app.document_processing.models import ProcessingError

from .models import ExtractionMetrics


GEMINI_MODEL = "gemini-3.5-flash-lite"
GEMINI_TIMEOUT_MS = 120_000
GEMINI_MAX_OUTPUT_TOKENS = 16384


def initialize_gemini_client(api_key: str | None = None) -> genai.Client:
    """Create a client only when requested, using an explicit or environment key."""
    resolved_key = api_key if api_key is not None else os.environ.get("GEMINI_API_KEY")
    if not resolved_key or not resolved_key.strip():
        raise ValueError("GEMINI_API_KEY is missing or blank.")

    try:
        return genai.Client(
            api_key=resolved_key.strip(),
            vertexai=False,
            http_options=types.HttpOptions(
                timeout=GEMINI_TIMEOUT_MS,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )
    except Exception:
        raise RuntimeError("Gemini client initialization failed.") from None


@dataclass
class GeminiResponse:
    """Result of one Gemini generation attempt."""

    text: str | None
    metrics: ExtractionMetrics
    error: ProcessingError | None = None

    @property
    def success(self) -> bool:
        """Indicate a completed response with usable text."""
        return self.error is None and self.text is not None


def generate_gemini_response(
    client: genai.Client,
    prompt: str,
    model: str = GEMINI_MODEL,
    max_output_tokens: int = GEMINI_MAX_OUTPUT_TOKENS,
    response_schema: dict[str, Any] | None = None,
) -> GeminiResponse:
    """Send one JSON generation request and retain provider usage metadata."""
    if not prompt.strip():
        raise ValueError("Prompt cannot be empty.")

    start_time = perf_counter()
    metrics = ExtractionMetrics(api_requests=1)

    try:
        response = client.models.generate_content(
            model=model,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                max_output_tokens=max_output_tokens,
                response_json_schema=response_schema,
            ),
        )

        usage = response.usage_metadata
        if usage is not None:
            metrics.input_tokens = usage.prompt_token_count
            metrics.output_tokens = usage.candidates_token_count
            metrics.total_tokens = usage.total_token_count

        candidates = response.candidates or []
        finish_reason = candidates[0].finish_reason if candidates else None
        if finish_reason != types.FinishReason.STOP:
            metrics.failed_requests = 1
            reason = (
                finish_reason.value
                if isinstance(finish_reason, types.FinishReason)
                else "UNKNOWN"
            )
            return GeminiResponse(
                text=None,
                metrics=metrics,
                error=ProcessingError(
                    error_code="GEMINI_INCOMPLETE_RESPONSE",
                    stage="ai_extraction",
                    message=f"Gemini generation stopped: {reason}.",
                    recoverable=True,
                ),
            )

        response_text = response.text
        if not response_text or not response_text.strip():
            metrics.failed_requests = 1
            return GeminiResponse(
                text=None,
                metrics=metrics,
                error=ProcessingError(
                    error_code="GEMINI_EMPTY_RESPONSE",
                    stage="ai_extraction",
                    message="Gemini returned no usable text.",
                    recoverable=True,
                ),
            )

        metrics.successful_requests = 1
        return GeminiResponse(text=response_text, metrics=metrics)

    except errors.APIError as error:
        metrics.failed_requests = 1
        return GeminiResponse(
            text=None,
            metrics=metrics,
            error=ProcessingError(
                error_code=f"GEMINI_API_{error.code}",
                stage="ai_extraction",
                message=f"Gemini API request failed with status {error.code}.",
                recoverable=error.code in {408, 429, 500, 502, 503, 504},
            ),
        )

    except Exception as error:
        metrics.failed_requests = 1
        return GeminiResponse(
            text=None,
            metrics=metrics,
            error=ProcessingError(
                error_code="GEMINI_REQUEST_ERROR",
                stage="ai_extraction",
                message=f"Gemini request failed: {type(error).__name__}.",
                recoverable=False,
            ),
        )

    finally:
        metrics.processing_time_seconds = perf_counter() - start_time
