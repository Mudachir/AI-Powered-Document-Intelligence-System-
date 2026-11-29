"""Test Gemini communication using injected clients without API requests."""

import os
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from google.genai import errors, types
import pytest

from app.ai_extraction.gemini_client import (
    GEMINI_MAX_OUTPUT_TOKENS,
    GEMINI_MODEL,
    GEMINI_TIMEOUT_MS,
    generate_gemini_response,
    initialize_gemini_client,
)


def _response(
    text: str | None = '{"invoices": []}',
    *,
    candidates: list[object] | None = None,
    usage: object | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        text=text,
        candidates=(
            [SimpleNamespace(finish_reason=types.FinishReason.STOP)]
            if candidates is None
            else candidates
        ),
        usage_metadata=usage,
    )


def test_successful_generation_preserves_raw_text_and_usage() -> None:
    client = MagicMock()
    raw_text = ' {"invoices": []}\n'
    client.models.generate_content.return_value = _response(
        raw_text,
        usage=SimpleNamespace(
            prompt_token_count=989,
            candidates_token_count=734,
            total_token_count=1723,
        ),
    )

    result = generate_gemini_response(client, "Extract invoice", model="test-model")

    assert result.success
    assert result.text == raw_text
    assert result.error is None
    assert result.metrics.api_requests == 1
    assert result.metrics.successful_requests == 1
    assert result.metrics.failed_requests == 0
    assert result.metrics.input_tokens == 989
    assert result.metrics.output_tokens == 734
    assert result.metrics.total_tokens == 1723
    assert result.metrics.processing_time_seconds is not None
    assert result.metrics.processing_time_seconds >= 0
    client.models.generate_content.assert_called_once()
    call = client.models.generate_content.call_args
    assert call.kwargs["model"] == "test-model"
    assert call.kwargs["contents"] == "Extract invoice"
    assert isinstance(call.kwargs["config"], types.GenerateContentConfig)
    assert call.kwargs["config"].response_mime_type == "application/json"
    assert call.kwargs["config"].max_output_tokens == GEMINI_MAX_OUTPUT_TOKENS


def test_custom_output_limit_and_default_model() -> None:
    client = MagicMock()
    client.models.generate_content.return_value = _response()
    generate_gemini_response(client, "Extract", max_output_tokens=512)
    call = client.models.generate_content.call_args
    assert call.kwargs["model"] == GEMINI_MODEL
    assert call.kwargs["config"].max_output_tokens == 512


def test_verified_default_output_limit() -> None:
    assert GEMINI_MAX_OUTPUT_TOKENS == 16384


def test_missing_usage_remains_null() -> None:
    client = MagicMock()
    client.models.generate_content.return_value = _response(usage=None)
    result = generate_gemini_response(client, "Extract")
    assert result.success
    assert result.metrics.input_tokens is None
    assert result.metrics.output_tokens is None
    assert result.metrics.total_tokens is None


def test_empty_prompt_rejected_before_request() -> None:
    client = MagicMock()
    with pytest.raises(ValueError, match="Prompt cannot be empty"):
        generate_gemini_response(client, "  \n")
    client.models.generate_content.assert_not_called()


def test_empty_response_is_failed_attempt() -> None:
    client = MagicMock()
    client.models.generate_content.return_value = _response(" \n")
    result = generate_gemini_response(client, "Extract")
    assert not result.success
    assert result.error.error_code == "GEMINI_EMPTY_RESPONSE"
    assert result.metrics.api_requests == result.metrics.failed_requests == 1
    assert result.metrics.successful_requests == 0


def test_missing_candidates_is_incomplete() -> None:
    client = MagicMock()
    client.models.generate_content.return_value = _response(candidates=[])
    result = generate_gemini_response(client, "Extract")
    assert not result.success
    assert result.error.error_code == "GEMINI_INCOMPLETE_RESPONSE"
    assert "UNKNOWN" in result.error.message
    assert result.error.recoverable
    assert result.metrics.failed_requests == 1


def test_truncated_response_is_incomplete() -> None:
    client = MagicMock()
    client.models.generate_content.return_value = _response(
        candidates=[SimpleNamespace(finish_reason=types.FinishReason.MAX_TOKENS)]
    )
    result = generate_gemini_response(client, "Extract")
    assert result.text is None
    assert result.error.error_code == "GEMINI_INCOMPLETE_RESPONSE"
    assert "MAX_TOKENS" in result.error.message
    assert result.metrics.failed_requests == 1


@pytest.mark.parametrize(
    ("status_code", "recoverable"),
    [(429, True), (401, False), (503, True)],
)
def test_api_errors_are_sanitized(
    status_code: int, recoverable: bool
) -> None:
    client = MagicMock()
    client.models.generate_content.side_effect = errors.APIError(
        status_code, {"error": {"message": "SENSITIVE_API_KEY"}}
    )
    result = generate_gemini_response(client, "Extract")
    assert not result.success
    assert result.error.error_code == f"GEMINI_API_{status_code}"
    assert result.error.recoverable is recoverable
    assert result.error.stage == "ai_extraction"
    assert "SENSITIVE_API_KEY" not in result.error.message
    assert result.metrics.failed_requests == 1
    assert result.metrics.processing_time_seconds is not None


def test_unexpected_error_is_sanitized() -> None:
    client = MagicMock()
    client.models.generate_content.side_effect = RuntimeError("SENSITIVE_API_KEY")
    result = generate_gemini_response(client, "Extract")
    assert result.error.error_code == "GEMINI_REQUEST_ERROR"
    assert "SENSITIVE_API_KEY" not in result.error.message
    assert not result.error.recoverable
    assert result.metrics.failed_requests == 1


def test_missing_and_blank_api_keys_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        initialize_gemini_client()
    monkeypatch.setenv("GEMINI_API_KEY", " \t")
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        initialize_gemini_client()


def test_client_initialization_uses_verified_options(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", " environment-key ")
    with patch("app.ai_extraction.gemini_client.genai.Client") as constructor:
        client = initialize_gemini_client()
    assert client is constructor.return_value
    constructor.assert_called_once()
    kwargs = constructor.call_args.kwargs
    assert kwargs["api_key"] == "environment-key"
    assert kwargs["vertexai"] is False
    assert kwargs["http_options"].timeout == GEMINI_TIMEOUT_MS
    assert kwargs["http_options"].retry_options.attempts == 1


def test_explicit_key_overrides_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "environment-key")
    with patch("app.ai_extraction.gemini_client.genai.Client") as constructor:
        initialize_gemini_client(api_key=" explicit-key ")
    assert constructor.call_args.kwargs["api_key"] == "explicit-key"


def test_client_initialization_error_hides_key() -> None:
    with patch(
        "app.ai_extraction.gemini_client.genai.Client",
        side_effect=RuntimeError("SENSITIVE_API_KEY"),
    ):
        with pytest.raises(RuntimeError, match="client initialization failed") as error:
            initialize_gemini_client(api_key="SENSITIVE_API_KEY")
    assert "SENSITIVE_API_KEY" not in str(error.value)


def test_import_without_api_key() -> None:
    environment = os.environ.copy()
    environment.pop("GEMINI_API_KEY", None)
    result = subprocess.run(
        [sys.executable, "-c", "import app.ai_extraction.gemini_client"],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
