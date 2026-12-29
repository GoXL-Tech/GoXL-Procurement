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

from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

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
