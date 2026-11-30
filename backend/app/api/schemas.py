"""Shared API response schemas."""

from typing import Literal

from pydantic import BaseModel

from app.storage.models import SafeError


class HealthResponse(BaseModel):
    """Application responsiveness response."""

    status: Literal["ok"] = "ok"


class ErrorResponse(BaseModel):
    """A consistent wrapper for sanitized API errors."""

    error: SafeError
