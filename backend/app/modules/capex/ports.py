"""The door to Purchase Orders, which the plan may use but must not require.

Projects & Budget and Department Views show a project's approved CAPEX beside what has
been **committed** against it. The commitment belongs to Purchase Orders, an optional
module a company buys separately, and `capex` depends on nothing, so the reader is
registered by the composition root (`app.main.wire_capex`) rather than imported.

`reader(db, actor)` returns `{project_id: {"orders": n, "committed_paise": v}}`, scoped to
the projects that person may see, or `None` when there is nobody to ask. `None` is not
zero: a company that has not bought Purchase Orders has not committed nothing, it simply
does not record commitments here, and the plan says so rather than drawing an empty bar.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from app.core.errors import Conflict
from app.core.principal import Principal

CommittedReader = Callable[[Session, Principal], dict[str, Any] | None]

_committed: CommittedReader | None = None


def register_committed(reader: CommittedReader | None) -> None:
    global _committed
    _committed = reader


def committed(db: Session, actor: Principal) -> dict[str, Any] | None:
    if _committed is None:
        return None
    return _committed(db, actor)


# reader(db, actor, project_id or None) -> {"asked_known", "received_known", "projects":
# {project_id: {"asked_paise", "at_rfq_paise", "received_paise"}}, "items": [...]}; the items
# only for one project. None when no module that buys is there to ask.
BuyingReader = Callable[[Session, Principal, uuid.UUID | None], dict[str, Any] | None]
# make(db, actor, project_id, business_model, names): a store or site of each name.
SiteMaker = Callable[[Session, Principal, uuid.UUID, str, list[str]], None]

_buying: BuyingReader | None = None
_sites: SiteMaker | None = None


def register_buying(reader: BuyingReader | None) -> None:
    global _buying
    _buying = reader


def register_sites(maker: SiteMaker | None) -> None:
    global _sites
    _sites = maker


def buying(db: Session, actor: Principal, project_id: uuid.UUID | None) -> dict[str, Any] | None:
    return None if _buying is None else _buying(db, actor, project_id)


def make_sites(
    db: Session, actor: Principal, project_id: uuid.UUID, model: str, names: list[str]
) -> None:
    if _sites is None:
        raise Conflict("this company does not have Inventory, so a site cannot be made here")
    _sites(db, actor, project_id, model, names)
