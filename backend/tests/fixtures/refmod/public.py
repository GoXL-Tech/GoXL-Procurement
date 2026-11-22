from __future__ import annotations

import uuid

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.platform.entitlements.public import ensure_available


def count_items(db: Session, org_id: uuid.UUID) -> int:
    """Public service other modules may call; checks availability itself."""
    ensure_available(db, org_id, "refmod.basic")
    n = db.scalar(select(func.count()).select_from(text("ref_items")))
    return int(n or 0)
