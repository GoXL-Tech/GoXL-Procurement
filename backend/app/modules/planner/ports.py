"""The doors to the two modules the plan reads but must not require.

A company can plan what it has to buy without having bought Material Master or
Requisitions, so `planner` depends on neither and the composition root
(`app.main.wire_planner`) registers both readers.

- **Project lines** (Material Master): what materials a project has, with their units and
  approved quantities — the list a plan row is picked from. `None` when nobody can be
  asked, and then a row cannot be added: it has to name a real project material.
- **Requisitions**: what has already been asked for on this project, so a planned row
  that somebody has acted on stops being nagged about; each carries its `status`, because
  a rejected or withdrawn one buys nothing. `None` means nobody is recording
  requisitions, and then no row is ever marked as raised — which is the truth, not a
  claim that nothing has been requested.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from app.core.principal import Principal

ProjectLines = Callable[[Session, Principal, uuid.UUID], list[dict[str, Any]] | None]
Requisitions = Callable[[Session, Principal, uuid.UUID], list[dict[str, Any]] | None]

_lines: ProjectLines | None = None
_requisitions: Requisitions | None = None


def register_project_lines(reader: ProjectLines | None) -> None:
    global _lines
    _lines = reader


def register_requisitions(reader: Requisitions | None) -> None:
    global _requisitions
    _requisitions = reader


def project_lines(
    db: Session, actor: Principal, project_id: uuid.UUID
) -> list[dict[str, Any]] | None:
    return None if _lines is None else _lines(db, actor, project_id)


def requisitions(
    db: Session, actor: Principal, project_id: uuid.UUID
) -> list[dict[str, Any]] | None:
    return None if _requisitions is None else _requisitions(db, actor, project_id)
