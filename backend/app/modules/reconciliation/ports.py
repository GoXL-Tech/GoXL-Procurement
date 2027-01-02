"""The one door to what other modules know: what was ordered and received of each material.
A company may reconcile its use without having bought Purchase Orders or Receive Material,
and then that figure is not shown."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from decimal import Decimal
from typing import NamedTuple

from sqlalchemy.orm import Session

from app.core.principal import Principal


class Bought(NamedTuple):
    """By item code. None: nobody records it, which is not the same as zero."""

    ordered: dict[str, Decimal] | None = None
    received: dict[str, Decimal] | None = None


Reader = Callable[[Session, Principal, uuid.UUID], Bought]
_bought: Reader | None = None


def register_bought(reader: Reader | None) -> None:
    global _bought
    _bought = reader


def bought(db: Session, actor: Principal, project_id: uuid.UUID) -> Bought:
    return Bought() if _bought is None else _bought(db, actor, project_id)
