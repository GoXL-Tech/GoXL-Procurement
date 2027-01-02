"""What this module listens to: a confirmed BOQ (`capex.boq_confirmed`), which it puts on the
project or proposes to a person (`boq.py`). Registered when the module is imported."""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.core.principal import OrgKind, Principal
from app.modules.materials import boq
from app.modules.materials.public import CAPABILITY
from app.platform.relay.public import Event, on


@on("capex.boq_confirmed", version=1, consumer="materials", capability=CAPABILITY)
def boq_confirmed(db: Session, event: Event) -> None:
    payload = event.payload
    lines = [x for x in payload["lines"] if x["line_type"] == "material"]
    # Whoever confirmed the BOQ is recorded as having set the lines; no right is taken over.
    actor = Principal(
        user_id=uuid.UUID(payload["confirmed_by"]), org_id=event.org_id, org_kind=OrgKind.BUYER
    )
    boq.receive(db, actor, uuid.UUID(payload["project_id"]), payload["draft_id"], lines)


@on("costing.items_changed", version=1, consumer="materials", capability=CAPABILITY)
def boq_items_changed(db: Session, event: Event) -> None:
    payload = event.payload
    lines = [x for x in payload["lines"] if x["line_type"] == "material"]
    actor = Principal(
        user_id=uuid.UUID(payload["changed_by"]), org_id=event.org_id, org_kind=OrgKind.BUYER
    )
    boq.revise(db, actor, uuid.UUID(payload["project_id"]), payload["boq_id"], lines)
