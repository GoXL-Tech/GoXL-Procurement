"""Ports the composition root fills in for the Notification Center.

A port is a function this module needs but may not import for itself. `notifications` is
a platform module, so it may not import an optional one (ADR-0013, boundary rule 2);
`app/main.py` is the one place that may know both, and it registers the real function here
when the other module is installed.

Nothing registered means the capability is simply absent, and the caller must treat that
as "cannot be verified" — never as permission to go ahead.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

# Negotiation, in a vendor's own tenant context: the rounds that vendor was invited to.
# Used to prove a vendor really was invited before any alert is written to its company.
VendorRoundReader = Callable[[Session], list[dict[str, Any]]]

_vendor_rounds: VendorRoundReader | None = None


def register_vendor_round_reader(read: VendorRoundReader) -> None:
    """Called once by the composition root when Negotiation is installed."""
    global _vendor_rounds
    _vendor_rounds = read


def unregister_vendor_round_reader() -> None:
    global _vendor_rounds
    _vendor_rounds = None


def vendor_round_reader_available() -> bool:
    return _vendor_rounds is not None


def vendor_rounds(db: Session) -> list[dict[str, Any]] | None:
    """The rounds this vendor was invited to, or None when nothing is registered."""
    if _vendor_rounds is None:
        return None
    return _vendor_rounds(db)
