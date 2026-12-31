"""Asking the AI to put figures into words, in one step.

The figures are the asking module's own, already limited to what the person may see. They go
out readable (rupees, percent, dates) and without ids, so nothing has to be worked out and
nothing internal is sent. What comes back is words beside the figures, never a figure of
record.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.integrations import ai
from app.platform.ai_gateway import service

MAX_FIGURES = 60_000
_ID = re.compile(r"(^|_)ids?$")
_UUID = re.compile(r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")

OFF = "AI is not switched on for this system yet."


def ready() -> bool:
    """Whether asking would give more than "no AI": lets a screen offer it or not."""
    p = ai.provider()
    if p.simulated:
        return bool(get_settings().ai_fixtures)
    return p.name != "none" and bool(getattr(p, "ready", True))


def _rupees(paise: int) -> str:
    whole, part = divmod(abs(paise), 100)
    digits = str(whole)
    head, tail = digits[:-3], digits[-3:]
    groups: list[str] = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    text = ",".join([*groups, tail]) + (f".{part:02d}" if part else "")
    return f"{'-' if paise < 0 else ''}Rs {text}"


def _plain(value: Any, key: str = "") -> Any:
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if _ID.search(str(k)) or _UUID.match(str(k)):
                continue
            name = re.sub(r"_(paise|bp)$", "", str(k))
            out[name if name not in out else str(k)] = _plain(v, str(k))
        return out
    if isinstance(value, list | tuple):
        return [_plain(v, key) for v in value]
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int) and key.endswith("_paise"):
        return _rupees(value)
    if isinstance(value, int | float) and key.endswith("_bp"):
        return f"{value / 100:g}%"
    if isinstance(value, Decimal | date | datetime | uuid.UUID):
        return str(value)
    return value


def figures(data: Any) -> str:
    """The figures as readable text, cut (and saying so) where they are very long."""
    text = json.dumps(_plain(data), ensure_ascii=False, default=str)
    return text if len(text) <= MAX_FIGURES else text[:MAX_FIGURES] + " ... (cut: too long)"


def ask(
    db: Session, *, capability: str, org_id: uuid.UUID, user_id: uuid.UUID, inputs: dict[str, Any]
) -> service.AiResult:
    ref = service.submit(
        db, capability=capability, org_id=org_id, requested_by=user_id, inputs=inputs
    )
    result = service.run(db, ref.id)
    assert result is not None  # it was made two lines up
    return result


def explain(
    db: Session,
    *,
    capability: str,
    org_id: uuid.UUID,
    user_id: uuid.UUID,
    data: Any,
    **inputs: Any,
) -> dict[str, Any]:
    """Words about `data`, or why there are none. Never an error: the figures stand alone."""
    if not ready():
        return {"available": False, "note": OFF, "narrative": "", "considerations": []}
    r = ask(
        db,
        capability=capability,
        org_id=org_id,
        user_id=user_id,
        inputs={**inputs, "figures": figures(data)},
    )
    said = r.output or {}
    return {
        "available": r.output is not None,
        "note": r.note,
        "narrative": said.get("narrative", ""),
        "considerations": said.get("considerations", []),
        "method": r.method,
        "simulated": r.simulated,
    }
