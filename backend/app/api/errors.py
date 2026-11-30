"""Safe client-facing operation errors."""

from fastapi import HTTPException


class OperationError(HTTPException):
    """Error whose code and message are fixed by the application."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(status_code=status)
        self.code = code
        self.safe_message = message
