"""Service Master: the catalogue of services, and a service's rates on one project.

Three jobs:

* **Categories** — how a company groups its services.
* **Services** — the service code, its title, the scope of work, its unit, its SAC code and
  whether it is still in use. A service is switched off, never deleted.
* **Project lines** — the tender rate, the CAPEX rate and the approved quantity for one
  service on one project.

A service is not a product: there is no HSN code, no brand list and no stock here.

Rules that are still open are **not** decided here: the service code is always supplied by
the caller and never generated (BRG-M1); nothing classifies a line as service or material
(BRG-M3); a SAC code is only checked for digits (BRG-M4); and no approved-scope value or
balance-to-award figure is worked out (BRG-M6).

Every change is written to the history log and published as a versioned event. A project is
used only after the registered project directory confirms it exists (see `directory.py`) and
the person has access to it.
"""

from __future__ import annotations

import re
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.events import publish
from app.core.principal import Principal
from app.modules.services import directory
from app.platform.access.public import in_scope
from app.platform.audit.public import record

MODULE = "services"
# Versioned events other modules may listen to. Nothing consumes them yet, and no relay
# delivers them: `publish` only writes them in this transaction (ADR-0010).
ITEM_CREATED = "services.item_created"
ITEM_UPDATED = "services.item_updated"
PROJECT_LINE_CHANGED = "services.project_line_changed"
EVENT_VERSION = 1

CATEGORY_SOURCES = ("reference", "organisation")
ITEM_STATUSES = ("active", "inactive")
LINE_SOURCES = ("manual", "boq", "import")
DEFAULT_LIMIT = 50
MAX_LIMIT = 200
MAX_PAISE = 2**63 - 1  # the rate columns are bigint
QUANTITY_LIMIT = Decimal(10) ** 14  # approved_qty is numeric(18, 4)
SAC = re.compile(r"^[0-9]{1,8}$")  # BRG-M4: digits only; the agreed length is still open

LIMITS = {
    "code": 32,
    "name": 120,
    "service_code": 40,
    "title": 200,
    "scope_of_work": 4000,
    "unit": 16,
    "source_ref": 64,
}
ITEM_FIELDS = (
    "id, service_code, title, scope_of_work, category_id, unit, sac_code, status,"
    " created_at, created_by, updated_at, updated_by"
)
LINE_FIELDS = (
    "id, project_id, item_id, tender_rate_paise, capex_rate_paise, approved_qty, source,"
    " source_ref, created_at, created_by, updated_at, updated_by"
)
COMPARED = ("tender_rate_paise", "capex_rate_paise", "approved_qty", "source")


class InvalidService(ValueError):
    """The caller asked for something that must not be stored."""


class ProjectsUnavailable(RuntimeError):
    """No project directory is registered, so a project cannot be confirmed."""


PROJECTS_VIEW_ALL = "projects.view_all"


class NoProjectAccess(PermissionError):
    """The person may not work on that project."""


# -- small helpers ----------------------------------------------------------------------


def _text(name: str, value: str | None, *, required: bool = False) -> str | None:
    if value is None or value.strip() == "":
        if required:
            raise InvalidService(f"{name} is required")
        return None
    cleaned = value.strip() if name == "scope_of_work" else " ".join(value.split())
    if len(cleaned) > LIMITS[name]:
        raise InvalidService(f"{name} is longer than {LIMITS[name]} characters")
    return cleaned


def _one_of(name: str, value: str, allowed: tuple[str, ...]) -> str:
    if value not in allowed:
        raise InvalidService(f"{name} must be one of {', '.join(allowed)}")
    return value


def _sac(value: str | None) -> str | None:
    if value is None or value.strip() == "":
        return None
    cleaned = value.strip()
    if not SAC.match(cleaned):
        raise InvalidService("sac_code must be digits only")
    return cleaned


def _money(name: str, value: int | None) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidService(f"{name} must be a whole number of paise")
    if value < 0:
        raise InvalidService(f"{name} cannot be negative")
    if value > MAX_PAISE:
        raise InvalidService(f"{name} is too large: at most {MAX_PAISE} paise")
    return value


def _quantity(value: str | int | float | None) -> str | None:
    """An approved quantity, kept as text so the database holds the exact decimal."""
    if value is None:
        return None
    try:
        amount = Decimal(str(value))
    except (ArithmeticError, TypeError, ValueError) as exc:
        raise InvalidService("approved_qty must be a number") from exc
    if not amount.is_finite():  # "NaN" and "Infinity" are numbers to Python
        raise InvalidService("approved_qty must be a number")
    if amount < 0:
        raise InvalidService("approved_qty cannot be negative")
    if amount >= QUANTITY_LIMIT:
        raise InvalidService("approved_qty is too large: at most 14 digits before the point")
    if amount.as_tuple().exponent < -4:  # type: ignore[operator]
        raise InvalidService("approved_qty allows at most 4 decimal places")
    return f"{amount:f}"  # a spreadsheet writes 0.0001 as "1E-4"


def _audit(
    db: Session, actor: Principal, action: str, subject_id: uuid.UUID, data: dict[str, Any]
) -> None:
    record(
        db,
        org_id=actor.org_id,
        action=action,
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
        subject_type=action.split(".")[1].rsplit("_", 1)[0],
        subject_id=str(subject_id),
        data=data,
    )


def _publish(db: Session, actor: Principal, event_type: str, payload: dict[str, Any]) -> None:
    """Write one event in the same transaction as the change that caused it."""
    publish(
        db,
        org_id=actor.org_id,
        module=MODULE,
        event_type=event_type,
        version=EVENT_VERSION,
        payload={"org_id": str(actor.org_id), **payload},
    )


def _differences(
    before: dict[str, Any], after: dict[str, Any], fields: tuple[str, ...]
) -> dict[str, dict[str, Any]]:
    """What really changed, field by field. Empty when the record is unchanged."""
    return {
        name: {"before": before[name], "after": after[name]}
        for name in fields
        if before[name] != after[name]
    }


def _exists(db: Session, table: str, column: str, value: str) -> bool:
    found = db.execute(
        text(
            f"SELECT 1 FROM {table} WHERE org_id = app_current_org()"  # noqa: S608 - fixed names
            f" AND {column} = :v LIMIT 1"
        ),
        {"v": value},
    ).first()
    return found is not None


def validate_item_fields(row: dict[str, Any]) -> None:
    """Check a service's fields without writing anything (used by the bulk import)."""
    _text("service_code", row.get("service_code"), required=True)
    _text("title", row.get("title"), required=True)
    _text("unit", row.get("unit"), required=True)
    _text("scope_of_work", row.get("scope_of_work"))
    _sac(row.get("sac_code"))


def validate_line_fields(row: dict[str, Any]) -> None:
    """Check a project line's figures without writing anything."""
    for name in ("tender_rate_paise", "capex_rate_paise"):
        _money(name, row.get(name))
    row["approved_qty"] = _quantity(row.get("approved_qty"))  # as it will be stored


def find_line_id(db: Session, project_id: uuid.UUID, item_id: uuid.UUID) -> uuid.UUID:
    """The id of the line for one service on one project. Raises LookupError if there is none."""
    line = _find_line(db, project_id, item_id)
    if line is None:
        raise LookupError("that service is not on this project")
    return uuid.UUID(line["id"])


# -- categories --------------------------------------------------------------------------


def _category_view(row: Any) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "code": row["code"],
        "name": row["name"],
        "source": row["source"],
        "created_at": row["created_at"],
    }


def list_categories(db: Session, actor: Principal) -> list[dict[str, Any]]:
    rows = (
        db.execute(
            text(
                "SELECT id, code, name, source, created_at FROM service_categories"
                " WHERE org_id = app_current_org() ORDER BY code"
            )
        )
        .mappings()
        .all()
    )
    return [_category_view(r) for r in rows]


def get_category(db: Session, category_id: uuid.UUID) -> dict[str, Any]:
    row = (
        db.execute(
            text(
                "SELECT id, code, name, source, created_at FROM service_categories"
                " WHERE id = :id AND org_id = app_current_org()"
            ),
            {"id": category_id},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise LookupError("category not found")
    return _category_view(row)


def create_category(db: Session, actor: Principal, *, code: str, name: str) -> dict[str, Any]:
    """A category the company makes for itself. No reference list is seeded: who owns the
    shared taxonomy is still open (BRG-O2)."""
    clean_code = _text("code", code, required=True)
    clean_name = _text("name", name, required=True)
    assert clean_code is not None and clean_name is not None
    if _exists(db, "service_categories", "code", clean_code):
        raise InvalidService(f"category code {clean_code} is already used")
    new_id = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO service_categories (id, org_id, code, name, source, created_by)"
            " VALUES (:id, :o, :code, :name, 'organisation', :by)"
        ),
        {
            "id": new_id,
            "o": actor.org_id,
            "code": clean_code,
            "name": clean_name,
            "by": actor.user_id,
        },
    )
    _audit(db, actor, "services.category_created", new_id, {"code": clean_code, "name": clean_name})
    return get_category(db, new_id)


def update_category(
    db: Session, actor: Principal, category_id: uuid.UUID, *, name: str
) -> dict[str, Any]:
    """Only the name changes. The code is how other records point at a category."""
    before = get_category(db, category_id)
    clean_name = _text("name", name, required=True)
    if clean_name == before["name"]:
        return before
    db.execute(
        text("UPDATE service_categories SET name = :name WHERE id = :id"),
        {"name": clean_name, "id": category_id},
    )
    _audit(
        db,
        actor,
        "services.category_updated",
        category_id,
        {
            "code": before["code"],
            "changed": {"name": {"before": before["name"], "after": clean_name}},
        },
    )
    return get_category(db, category_id)


# -- the catalogue -----------------------------------------------------------------------


def _item_view(row: Any) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "service_code": row["service_code"],
        "title": row["title"],
        "scope_of_work": row["scope_of_work"],
        "category_id": str(row["category_id"]) if row["category_id"] else None,
        "unit": row["unit"],
        "sac_code": row["sac_code"],
        "status": row["status"],
        "created_at": row["created_at"],
        "created_by": str(row["created_by"]) if row["created_by"] else None,
        "updated_at": row["updated_at"],
        "updated_by": str(row["updated_by"]) if row["updated_by"] else None,
    }


def get_item(db: Session, item_id: uuid.UUID) -> dict[str, Any]:
    row = (
        db.execute(
            text(
                f"SELECT {ITEM_FIELDS} FROM service_items"  # noqa: S608 - fixed column list
                " WHERE id = :id AND org_id = app_current_org()"
            ),
            {"id": item_id},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise LookupError("service not found")
    return _item_view(row)


def count_items(
    db: Session,
    *,
    search: str | None = None,
    category_id: uuid.UUID | None = None,
    status: str | None = None,
    project_id: uuid.UUID | None = None,
) -> int:
    """How many services match, for the count the screen shows."""
    total = db.scalar(
        text(
            "SELECT count(*) FROM service_items WHERE org_id = app_current_org()"
            " AND (CAST(:status AS varchar) IS NULL OR status = :status)"
            " AND (CAST(:category AS uuid) IS NULL OR category_id = CAST(:category AS uuid))"
            " AND (CAST(:pattern AS varchar) IS NULL OR service_code ILIKE :pattern"
            "      OR title ILIKE :pattern OR coalesce(scope_of_work, '') ILIKE :pattern)"
            " AND (CAST(:project AS uuid) IS NULL OR id IN (SELECT item_id"
            " FROM service_project_lines WHERE project_id = :project))"
        ),
        {"status": status, "category": category_id, "pattern": search, "project": project_id},
    )
    return int(total or 0)


def list_items(
    db: Session,
    actor: Principal,
    *,
    search: str | None = None,
    category_id: uuid.UUID | None = None,
    status: str | None = None,
    limit: int = DEFAULT_LIMIT,
    after_code: str | None = None,
    project_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """The catalogue, by service code. `search` matches the code, the title or the scope of
    work, whatever the letter case."""
    size = max(1, min(limit, MAX_LIMIT))
    if status is not None:
        _one_of("status", status, ITEM_STATUSES)
    pattern = f"%{search.strip()}%" if search and search.strip() else None
    rows = (
        db.execute(
            text(
                f"SELECT {ITEM_FIELDS} FROM service_items"  # noqa: S608 - fixed column list
                " WHERE org_id = app_current_org()"
                " AND (CAST(:status AS varchar) IS NULL OR status = :status)"
                " AND (CAST(:category AS uuid) IS NULL OR category_id = CAST(:category AS uuid))"
                " AND (CAST(:pattern AS varchar) IS NULL OR service_code ILIKE :pattern"
                "      OR title ILIKE :pattern OR coalesce(scope_of_work, '') ILIKE :pattern)"
                " AND (CAST(:project AS uuid) IS NULL OR id IN (SELECT item_id"
                " FROM service_project_lines WHERE project_id = :project))"
                " AND (CAST(:after AS varchar) IS NULL OR service_code > CAST(:after AS varchar))"
                " ORDER BY service_code LIMIT :limit"
            ),
            {
                "status": status,
                "category": category_id,
                "pattern": pattern,
                "after": after_code,
                "project": project_id,
                "limit": size + 1,
            },
        )
        .mappings()
        .all()
    )
    more = len(rows) > size
    items = [_item_view(r) for r in rows[:size]]
    return {
        "items": items,
        "next": {"after_code": items[-1]["service_code"]} if more and items else None,
        "total": count_items(
            db, search=pattern, category_id=category_id, status=status, project_id=project_id
        ),
    }


def create_item(
    db: Session,
    actor: Principal,
    *,
    service_code: str,
    title: str,
    unit: str,
    scope_of_work: str | None = None,
    category_id: uuid.UUID | None = None,
    sac_code: str | None = None,
    audit: bool = True,
    source: str = "manual",
    source_ref: str | None = None,
) -> dict[str, Any]:
    """Add a service. The code is always supplied: nothing generates one (BRG-M1).

    `audit=False` is used by the bulk import, which writes one history entry for the whole
    sheet; `source` and `source_ref` then say which upload the service came from. The event
    is always published, so a listener sees every service however it was added.
    """
    code = _text("service_code", service_code, required=True)
    assert code is not None
    if _exists(db, "service_items", "service_code", code):
        raise InvalidService(f"service code {code} is already used")
    if category_id is not None:
        get_category(db, category_id)  # must be this company's category
    new_id = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO service_items (id, org_id, service_code, title, scope_of_work,"
            " category_id, unit, sac_code, created_by, updated_by)"
            " VALUES (:id, :o, :code, :title, :scope, :cat, :unit, :sac, :by, :by)"
        ),
        {
            "id": new_id,
            "o": actor.org_id,
            "code": code,
            "title": _text("title", title, required=True),
            "scope": _text("scope_of_work", scope_of_work),
            "cat": category_id,
            "unit": _text("unit", unit, required=True),
            "sac": _sac(sac_code),
            "by": actor.user_id,
        },
    )
    if audit:
        _audit(db, actor, "services.item_created", new_id, {"service_code": code})
    created = get_item(db, new_id)
    _publish(
        db,
        actor,
        ITEM_CREATED,
        {
            "item_id": created["id"],
            "service_code": created["service_code"],
            "title": created["title"],
            "unit": created["unit"],
            "category_id": created["category_id"],
            "sac_code": created["sac_code"],
            "status": created["status"],
            "source": _one_of("source", source, LINE_SOURCES),
            "source_ref": _text("source_ref", source_ref),
        },
    )
    return created


EDITABLE = ("title", "scope_of_work", "category_id", "unit", "sac_code")


def update_item(
    db: Session, actor: Principal, item_id: uuid.UUID, changes: dict[str, Any]
) -> dict[str, Any]:
    """Change a service. The service code never changes: other records point at it."""
    before = get_item(db, item_id)
    unknown = sorted(set(changes) - set(EDITABLE))
    if unknown:
        raise InvalidService(f"cannot change: {', '.join(unknown)}")
    if not changes:
        return before

    clean: dict[str, Any] = {}
    if "title" in changes:
        clean["title"] = _text("title", changes["title"], required=True)
    if "scope_of_work" in changes:
        clean["scope_of_work"] = _text("scope_of_work", changes["scope_of_work"])
    if "unit" in changes:
        clean["unit"] = _text("unit", changes["unit"], required=True)
    if "sac_code" in changes:
        clean["sac_code"] = _sac(changes["sac_code"])
    if "category_id" in changes:
        category_id = changes["category_id"]
        if category_id is not None:
            get_category(db, uuid.UUID(str(category_id)))
        clean["category_id"] = category_id

    sets = ", ".join(f"{name} = :{name}" for name in clean)
    db.execute(
        text(
            f"UPDATE service_items SET {sets}, updated_at = now(), updated_by = :by"  # noqa: S608
            " WHERE id = :id AND org_id = app_current_org()"
        ),
        {**clean, "by": actor.user_id, "id": item_id},
    )
    after = get_item(db, item_id)
    changed = _differences(before, after, tuple(clean))
    if not changed:
        return after  # the values sent were the ones already stored
    _audit(
        db,
        actor,
        "services.item_updated",
        item_id,
        {"service_code": before["service_code"], "changed": changed},
    )
    _publish(
        db,
        actor,
        ITEM_UPDATED,
        {
            "item_id": after["id"],
            "service_code": after["service_code"],
            "status": after["status"],
            "reason": "edited",
            "changed": changed,
        },
    )
    return after


def set_item_status(
    db: Session, actor: Principal, item_id: uuid.UUID, status: str
) -> dict[str, Any]:
    """Switch a service off or back on. A service is never deleted: requisitions, RFQs and
    service orders keep pointing at it."""
    _one_of("status", status, ITEM_STATUSES)
    before = get_item(db, item_id)
    if before["status"] == status:
        return before
    db.execute(
        text(
            "UPDATE service_items SET status = :s, updated_at = now(), updated_by = :by"
            " WHERE id = :id AND org_id = app_current_org()"
        ),
        {"s": status, "by": actor.user_id, "id": item_id},
    )
    _audit(
        db,
        actor,
        "services.item_status_changed",
        item_id,
        {"service_code": before["service_code"], "before": before["status"], "after": status},
    )
    after = get_item(db, item_id)
    _publish(
        db,
        actor,
        ITEM_UPDATED,
        {
            "item_id": after["id"],
            "service_code": after["service_code"],
            "status": after["status"],
            "reason": "activated" if status == "active" else "deactivated",
            "changed": {"status": {"before": before["status"], "after": status}},
        },
    )
    return after


# -- a service on a project --------------------------------------------------------------


def ensure_project(
    db: Session,
    actor: Principal,
    project_id: uuid.UUID,
    *,
    reading: bool = False,
    known_project: bool = False,
) -> None:
    """Two checks before a project is used, and no guessing in between.

    1. The registered project directory must confirm the project exists in this company.
       If no directory is registered - the `projects` module is not built - the work is
       refused. An unchecked project id is never stored.
    2. The person must have access to that project (`access.public.in_scope`).
       To read, `projects.view_all` ("see every project of the company") is enough.
       `known_project` leaves this check out: the project's own confirmed BOQ is setting its
       lines, and no person is choosing the project.
    """
    if not directory.project_directory_available():
        raise ProjectsUnavailable(
            "project work needs the projects module, which is not available yet;"
            " a service's project rates cannot be set until it is"
        )
    if not directory.check_project(db, actor.org_id, project_id):
        raise InvalidService("unknown project")
    if known_project or (reading and PROJECTS_VIEW_ALL in actor.permissions):
        return
    if not in_scope(db, actor, "project", project_id):
        raise NoProjectAccess("you do not have access to that project")


def _line_view(row: Any) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "project_id": str(row["project_id"]),
        "item_id": str(row["item_id"]),
        "tender_rate_paise": row["tender_rate_paise"],
        "capex_rate_paise": row["capex_rate_paise"],
        "approved_qty": str(row["approved_qty"]) if row["approved_qty"] is not None else None,
        "source": row["source"],
        "source_ref": row["source_ref"],
        "created_at": row["created_at"],
        "created_by": str(row["created_by"]) if row["created_by"] else None,
        "updated_at": row["updated_at"],
        "updated_by": str(row["updated_by"]) if row["updated_by"] else None,
    }


def _find_line(db: Session, project_id: uuid.UUID, item_id: uuid.UUID) -> dict[str, Any] | None:
    row = (
        db.execute(
            text(
                f"SELECT {LINE_FIELDS} FROM service_project_lines"  # noqa: S608 - fixed list
                " WHERE org_id = app_current_org() AND project_id = :p AND item_id = :i"
            ),
            {"p": project_id, "i": item_id},
        )
        .mappings()
        .first()
    )
    return _line_view(row) if row is not None else None


def list_project_lines(
    db: Session, actor: Principal, project_id: uuid.UUID
) -> list[dict[str, Any]]:
    """Every service on one project, with its rates and approved quantity."""
    ensure_project(db, actor, project_id, reading=True)
    rows = (
        db.execute(
            text(
                f"SELECT {LINE_FIELDS} FROM service_project_lines"  # noqa: S608 - fixed list
                " WHERE org_id = app_current_org() AND project_id = :p"
                " ORDER BY created_at, id"
            ),
            {"p": project_id},
        )
        .mappings()
        .all()
    )
    views = [_line_view(r) for r in rows]
    for view in views:
        item = get_item(db, uuid.UUID(view["item_id"]))
        view["service_code"] = item["service_code"]
        view["title"] = item["title"]
        view["unit"] = item["unit"]
        view["status"] = item["status"]
    return views


def set_project_line(
    db: Session,
    actor: Principal,
    *,
    project_id: uuid.UUID,
    item_id: uuid.UUID,
    tender_rate_paise: int | None = None,
    capex_rate_paise: int | None = None,
    approved_qty: str | int | float | None = None,
    source: str = "manual",
    source_ref: str | None = None,
    audit: bool = True,
    known_project: bool = False,
) -> dict[str, Any]:
    """Put an existing service on a project, or change what it already has there.

    One line per service per project, so sending it twice updates the same line.
    """
    ensure_project(db, actor, project_id, known_project=known_project)
    item = get_item(db, item_id)  # must be this company's service
    _one_of("source", source, LINE_SOURCES)
    before = _find_line(db, project_id, item_id)
    db.execute(
        text(
            "INSERT INTO service_project_lines (id, org_id, project_id, item_id,"
            " tender_rate_paise, capex_rate_paise, approved_qty, source, source_ref,"
            " created_by, updated_by)"
            " VALUES (:id, :o, :p, :i, :tender, :capex, CAST(:qty AS numeric), :src, :ref,"
            " :by, :by)"
            " ON CONFLICT (org_id, project_id, item_id) DO UPDATE SET"
            " tender_rate_paise = :tender, capex_rate_paise = :capex,"
            " approved_qty = CAST(:qty AS numeric), source = :src, source_ref = :ref,"
            " updated_at = now(), updated_by = :by"
        ),
        {
            "id": uuid.uuid4(),
            "o": actor.org_id,
            "p": project_id,
            "i": item_id,
            "tender": _money("tender_rate_paise", tender_rate_paise),
            "capex": _money("capex_rate_paise", capex_rate_paise),
            "qty": _quantity(approved_qty),
            "src": source,
            "ref": _text("source_ref", source_ref),
            "by": actor.user_id,
        },
    )
    after = _find_line(db, project_id, item_id)
    assert after is not None
    changed = (
        {name: {"before": None, "after": after[name]} for name in COMPARED}
        if before is None
        else _differences(before, after, COMPARED)
    )
    if not changed:
        return after  # the same figures were sent again: nothing changed
    if audit:
        _audit(
            db,
            actor,
            "services.project_line_set",
            uuid.UUID(after["id"]),
            {
                "project_id": str(project_id),
                "service_code": item["service_code"],
                "changed": changed,
            },
        )
    _publish(
        db,
        actor,
        PROJECT_LINE_CHANGED,
        {
            "line_id": after["id"],
            "project_id": str(project_id),
            "item_id": str(item_id),
            "service_code": item["service_code"],
            "source": after["source"],
            "added": before is None,
            "changed": changed,
        },
    )
    return after
