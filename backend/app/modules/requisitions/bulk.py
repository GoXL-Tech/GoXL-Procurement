"""Bulk upload: many requisitions from one sheet (screen 12, "Bulk upload (Excel)").

The sheet is read with the shared reader in `app.core.sheets`, so a CSV and an .xlsx are
read the same safe way: the first worksheet, a header row, everything as text, no formula
worked out.

**All or nothing.** Every row is validated first and the whole upload is refused if any row
is wrong, with the row numbers and what is wrong with each. Material Master's import works
in two steps - upload, review, confirm - because a catalogue import is large and a person
wants to see it before it lands. A requisition sheet is a handful of lines somebody typed
this morning, so one step with a clear refusal is kinder than a staging table.

Rows arrive as drafts. Nothing is submitted for approval by an upload: the raiser still
chooses what to send and when.
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy.orm import Session

from app.core import sheets
from app.core.errors import Conflict
from app.core.principal import Principal
from app.modules.materials.public import project_items
from app.modules.requisitions import service
from app.modules.requisitions.stock import stores_for
from app.platform.projects.public import departments, require_visible

COLUMNS = (
    "kind",
    "item_code",
    "description",
    "uom",
    "quantity",
    "required_by",
    "department",
    "store",
    "location",
    "priority",
    "estimated_rate_paise",
    "sac_code",
    "scope",
    "specification",
    "remarks",
)
REQUIRED = ("kind", "quantity", "required_by")
MAX_ROWS = 200


def template() -> dict[str, Any]:
    """What the sheet should look like, for the screen's "download template" link."""
    return {
        "columns": list(COLUMNS),
        "required": list(REQUIRED),
        "notes": {
            "kind": f"one of {', '.join(service.KINDS)}",
            "item_code": "the Material Master code; for a material requisition only",
            "required_by": "YYYY-MM-DD",
            "priority": f"one of {', '.join(service.PRIORITIES)} (default normal)",
            "estimated_rate_paise": "whole paise; for a material it defaults to the"
            " project's CAPEX rate",
            "department": "the department name as it appears on the project",
            "store": "the store it is for, as it appears on the project; optional",
        },
    }


def _decimal(value: str, field: str) -> Decimal:
    try:
        return Decimal(value)
    except InvalidOperation as exc:
        raise ValueError(f"{field} is not a number") from exc


def _date(value: str) -> dt.date:
    try:
        return dt.date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("required_by must be a date like 2026-12-31") from exc


def _row_to_arguments(
    row: dict[str, str],
    *,
    items: dict[str, uuid.UUID],
    departments: dict[str, uuid.UUID],
    stores: dict[str, uuid.UUID],
) -> dict[str, Any]:
    missing = [c for c in REQUIRED if not row.get(c)]
    if missing:
        raise ValueError(f"missing {', '.join(missing)}")
    kind = row["kind"].strip().lower()
    if kind not in service.KINDS:
        raise ValueError(f"kind must be one of {', '.join(service.KINDS)}")

    arguments: dict[str, Any] = {
        "kind": kind,
        "quantity": _decimal(row["quantity"], "quantity"),
        "required_by": _date(row["required_by"].strip()),
        "description": (row.get("description") or "").strip() or None,
        "uom": (row.get("uom") or "").strip() or None,
        "location": (row.get("location") or "").strip() or None,
        "priority": (row.get("priority") or "normal").strip().lower(),
        "specification": (row.get("specification") or "").strip() or None,
        "remarks": (row.get("remarks") or "").strip() or None,
    }
    if kind == "service":
        arguments["sac_code"] = (row.get("sac_code") or "").strip() or None
        arguments["scope"] = (row.get("scope") or "").strip() or None
    rate = (row.get("estimated_rate_paise") or "").strip()
    if rate:
        arguments["estimated_rate_paise"] = int(_decimal(rate, "estimated_rate_paise"))

    code = (row.get("item_code") or "").strip()
    if kind == "material":
        if not code:
            raise ValueError("a material row needs an item_code")
        if code not in items:
            raise ValueError(f"no material on this project has the code {code!r}")
        arguments["item_id"] = items[code]
    elif code:
        raise ValueError("only a material row may name an item_code")

    name = (row.get("department") or "").strip()
    if name:
        if name not in departments:
            raise ValueError(f"this project has no department called {name!r}")
        arguments["department_id"] = departments[name]

    store = (row.get("store") or "").strip()
    if store:
        if store not in stores:
            raise ValueError(f"this project has no store called {store!r}")
        arguments["store_id"] = stores[store]
    return arguments


def upload(
    db: Session, actor: Principal, *, project_id: uuid.UUID, data: bytes, filename: str
) -> list[dict[str, Any]]:
    """Read the sheet and create one draft per row, or refuse the whole upload."""
    project = require_visible(db, actor, project_id)
    try:
        table = sheets.read_table(data, filename)
    except sheets.InvalidSheet as exc:
        raise Conflict(str(exc)) from exc
    if not table:
        raise Conflict("the sheet has no rows")
    if len(table) > MAX_ROWS:
        raise Conflict(f"an upload holds at most {MAX_ROWS} rows; this one has {len(table)}")
    unknown = sorted(set(table[0]) - set(COLUMNS))
    if unknown:
        raise Conflict(f"columns this sheet should not have: {', '.join(unknown)}")

    items = {
        line["item_code"]: uuid.UUID(line["item_id"])
        for line in project_items(db, actor, project_id)
    }
    by_name = {d.name: d.id for d in departments(db, project_id)}
    stores = {name: store for store, name in stores_for(db, actor, project_id).items()}

    prepared: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for number, row in enumerate(table, start=2):  # row 1 is the header
        try:
            prepared.append(_row_to_arguments(row, items=items, departments=by_name, stores=stores))
        except ValueError as exc:
            errors.append({"row": number, "problem": str(exc)})
    if errors:
        raise Conflict(
            "the upload was refused and nothing was created: "
            + "; ".join(f"row {e['row']}: {e['problem']}" for e in errors[:20])
        )

    created = []
    for arguments in prepared:
        created.append(service.create(db, actor, project_id=project.id, **arguments))
    return created
