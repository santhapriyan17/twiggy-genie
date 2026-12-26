"""Business error type and the complete list of error codes."""

from __future__ import annotations

from typing import Any

ERROR_CODES: dict[str, int] = {  # code -> HTTP status used by the REST API
    "UNAUTHORIZED": 401,
    "FORBIDDEN": 403,
    "INVALID_REQUEST": 422,
    "RESTAURANT_NOT_FOUND": 404,
    "DISH_NOT_FOUND": 404,
    "ORDER_NOT_FOUND": 404,
    "SESSION_NOT_FOUND": 404,
    "RESTAURANT_CLOSED": 409,
    "OUT_OF_CITY": 409,
    "DELIVERY_OUT_OF_RANGE": 409,
    "DIET_VIOLATION": 409,
    "ALLERGEN": 409,
    "ALLERGEN_UNVERIFIABLE": 409,
    "ALLERGEN_DATA_UNVERIFIED": 409,
    "ITEM_PRICE_LIMIT": 409,
    "ORDER_LIMIT_EXCEEDED": 409,
    "BUDGET_EXCEEDED": 409,
    "ETA_LIMIT_EXCEEDED": 409,
    "CONSTRAINT_CONFLICT": 409,
    "CART_RESTAURANT_MISMATCH": 409,
    "CART_EMPTY": 409,
    "INVALID_QUANTITY": 422,
    "CONFIRMATION_INVALID": 409,
    "CONFIRMATION_EXPIRED": 409,
    "CONFIRMATION_STALE": 409,
    "NOT_CANCELLABLE": 409,
    "SESSION_CONFLICT": 409,
    "SESSION_BUSY": 409,
    "AGENT_TIMEOUT": 504,
    "EMAIL_TAKEN": 409,
    "RATE_LIMITED": 429,
    "INTERNAL_ERROR": 500,
}


class DomainError(Exception):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        if code not in ERROR_CODES:
            raise ValueError(f"unknown error code {code}")
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}

    @property
    def http_status(self) -> int:
        return ERROR_CODES[self.code]

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "details": self.details}
