"""Problem responses (RFC 9457)."""

from __future__ import annotations

from fastapi import HTTPException


class NotAvailable(HTTPException):
    """Capability not available to this organisation. 404 so existence is not disclosed."""

    def __init__(self) -> None:
        super().__init__(status_code=404, detail="Not found")


class Forbidden(HTTPException):
    def __init__(self, detail: str = "Forbidden") -> None:
        super().__init__(status_code=403, detail=detail)


class Unauthenticated(HTTPException):
    def __init__(self) -> None:
        super().__init__(status_code=401, detail="Authentication required")


class Conflict(HTTPException):
    def __init__(self, detail: str) -> None:
        super().__init__(status_code=409, detail=detail)
