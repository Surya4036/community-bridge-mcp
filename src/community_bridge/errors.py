"""Business error codes (SPEC Appendix B)."""

from enum import StrEnum
from typing import Any


class ErrorCode(StrEnum):
    VALIDATION_ERROR = "VALIDATION_ERROR"
    FORBIDDEN = "FORBIDDEN"
    NOT_FOUND = "NOT_FOUND"
    INVALID_STATE = "INVALID_STATE"
    INSUFFICIENT_FUNDS = "INSUFFICIENT_FUNDS"
    IDEMPOTENCY_CONFLICT = "IDEMPOTENCY_CONFLICT"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class BusinessError(Exception):
    """An expected failure. Raising it inside a write transaction rolls the transaction back."""

    def __init__(self, code: ErrorCode, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.extra = extra

    def to_dict(self) -> dict[str, Any]:
        return {"code": str(self.code), "message": self.message, **self.extra}


def validation_error(message: str, *fields: str) -> BusinessError:
    return BusinessError(ErrorCode.VALIDATION_ERROR, message, fields=sorted(fields))
