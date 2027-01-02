"""Ports the composition root fills in for the Notification Center.

A port is a function this module needs but may not import for itself. `notifications` is
a platform module, so it may not import an optional one (ADR-0013, boundary rule 2);
`app/main.py` is the one place that may know both, and it registers the real function here
when the other module is installed.

Nothing registered means the capability is simply absent, and the caller must treat that
as "cannot be verified" — never as permission to go ahead.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

# Negotiation, in a vendor's own tenant context: the rounds that vendor was invited to.
# Used to prove a vendor really was invited before any alert is written to its company.
VendorRoundReader = Callable[[Session], list[dict[str, Any]]]

# Vendors, in a buying company's context: the vendor organisations that company works
# with, whatever the state of the relationship. Used by the automatic certificate-expiry
# job to know which vendors to visit; it reads none of that module's tables itself.
VendorDirectory = Callable[[Session, uuid.UUID], list[uuid.UUID]]

# Which of these alerts ask for something that has been done since. The module that sent them
# answers for its own alerts, from their `dedupe_key`s: a sender may not change another
# person's inbox, so this is worked out each time the inbox is read.
FinishedReader = Callable[[Session, list[str]], set[str]]

_vendor_rounds: VendorRoundReader | None = None
_finished: dict[str, FinishedReader] = {}
_vendor_directory: VendorDirectory | None = None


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


def register_finished_reader(source_module: str, read: FinishedReader) -> None:
    """Called once by a module that sends alerts asking for an action."""
    _finished[source_module] = read


def finished(db: Session, source_module: str, keys: list[str]) -> set[str]:
    read = _finished.get(source_module)
    return read(db, keys) if read is not None and keys else set()


def register_vendor_directory(read: VendorDirectory) -> None:
    """Called once by the composition root when Vendor Management is installed."""
    global _vendor_directory
    _vendor_directory = read


def unregister_vendor_directory() -> None:
    global _vendor_directory
    _vendor_directory = None


def vendor_directory_available() -> bool:
    return _vendor_directory is not None


def vendor_directory(db: Session, buyer_org_id: uuid.UUID) -> list[uuid.UUID] | None:
    """The vendors this buying company works with, or None when nothing is registered."""
    if _vendor_directory is None:
        return None
    return _vendor_directory(db, buyer_org_id)
