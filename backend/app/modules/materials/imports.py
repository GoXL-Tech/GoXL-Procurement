"""Bulk upload of materials and of project rates, from a CSV or Excel sheet.

Two steps, always:

1. **Upload and check.** The sheet is read, every row is checked, and the result is kept as
   an import record: the rows that passed, and a line-by-line report of the rows that did
   not. **Nothing reaches the catalogue yet.**
2. **Confirm or cancel.** On confirm, only the rows that passed are applied, in one
   transaction. On cancel, nothing happens. An import can be decided only once.

The file itself is kept through the documents module, so there is always a copy of what was
uploaded.

No open business rule is decided here: an item code must be in the sheet and is never
generated (BRG-M1), an HSN code is only checked for digits (BRG-M4), brands are a free list
(BRG-M5), and rates are given in paise, so no rupee conversion is invented.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.principal import Principal
from app.modules.materials import service, sheets
from app.platform.documents.public import InvalidDocument, store

MODULE = "materials"
PURPOSE = "material_import"
KINDS = ("items", "project_lines")
STATUSES = ("checked", "applied", "cancelled")
MAX_ERRORS = 200
MAX_FILE_MB = 5  # the same as `material_import` in manifest.yaml

ITEM_COLUMNS = (
    "item_code",
    "description",
    "uom",
    "specification",
    "category_code",
    "hsn_code",
    "approved_brands",
)
LINE_COLUMNS = (
    "item_code",
    "tender_rate_paise",
    "capex_rate_paise",
    "benchmark_rate_paise",
    "approved_qty",
)
REQUIRED = {"items": ("item_code", "description", "uom"), "project_lines": ("item_code",)}

FIELDS = (
    "id, kind, project_id, document_id, filename, status, rows_total, rows_accepted,"
    " rows_rejected, errors, accepted_rows, created_at, created_by, decided_at, decided_by"
)


def columns_for(kind: str) -> tuple[str, ...]:
    """What the sheet may contain, so the front end can show a template."""
    return ITEM_COLUMNS if kind == "items" else LINE_COLUMNS


def _int(value: str, name: str) -> int | None:
    if value == "":
        return None
    try:
        amount = int(value.replace(",", ""))
    except ValueError as exc:
        raise service.InvalidMaterial(f"{name} must be a whole number of paise") from exc
    if amount < 0:
        raise service.InvalidMaterial(f"{name} cannot be negative")
    return amount


def _check_item_row(
    db: Session, row: dict[str, str], categories: dict[str, uuid.UUID], seen: set[str]
) -> dict[str, Any]:
    code = " ".join(row.get("item_code", "").split())  # as the catalogue keeps it
    if not code:
        raise service.InvalidMaterial("item_code is required and is never generated")
    if code in seen:
        raise service.InvalidMaterial(f"item code {code} appears twice in this sheet")
    if service._exists(db, "material_items", "item_code", code):
        raise service.InvalidMaterial(f"item code {code} is already in the catalogue")
    category_code = row.get("category_code", "").strip()
    category_id: str | None = None
    if category_code:
        if category_code not in categories:
            raise service.InvalidMaterial(f"unknown category code {category_code}")
        category_id = str(categories[category_code])
    brands = [b.strip() for b in row.get("approved_brands", "").split(";") if b.strip()]
    return {
        "item_code": code,
        "description": row.get("description", ""),
        "uom": row.get("uom", ""),
        "specification": row.get("specification", "") or None,
        "category_id": category_id,
        "hsn_code": row.get("hsn_code", "") or None,
        "approved_brands": brands,
    }


def _check_line_row(
    db: Session, row: dict[str, str], items: dict[str, uuid.UUID], seen: set[str]
) -> dict[str, Any]:
    code = row.get("item_code", "").strip()
    if not code:
        raise service.InvalidMaterial("item_code is required")
    if code in seen:
        raise service.InvalidMaterial(f"item code {code} appears twice in this sheet")
    if code not in items:
        # A sheet of rates never creates a material: it is assigned to a project.
        raise service.InvalidMaterial(f"{code} is not in the catalogue; add the material first")
    return {
        "item_code": code,
        "item_id": str(items[code]),
        "tender_rate_paise": _int(row.get("tender_rate_paise", "").strip(), "tender_rate_paise"),
        "capex_rate_paise": _int(row.get("capex_rate_paise", "").strip(), "capex_rate_paise"),
        "benchmark_rate_paise": _int(
            row.get("benchmark_rate_paise", "").strip(), "benchmark_rate_paise"
        ),
        "approved_qty": row.get("approved_qty", "").strip() or None,
    }


def check(
    db: Session,
    actor: Principal,
    *,
    kind: str,
    filename: str,
    data: bytes,
    project_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Step 1: read the sheet, check every row, keep the result. Nothing is applied."""
    if kind not in KINDS:
        raise service.InvalidMaterial(f"kind must be one of {', '.join(KINDS)}")
    if kind == "project_lines":
        if project_id is None:
            raise service.InvalidMaterial("a sheet of project rates must name its project")
        # Keeps the project safeguard: refuses with 503 while the projects module is absent.
        service.ensure_project(db, actor, project_id)

    if len(data) > MAX_FILE_MB * 1024 * 1024:
        raise sheets.InvalidSheet(f"the file is larger than {MAX_FILE_MB} MB")
    table = sheets.read_table(data)
    missing = [c for c in REQUIRED[kind] if c not in table[0][1]]
    if missing:
        raise sheets.InvalidSheet(f"the sheet needs these columns: {', '.join(missing)}")

    categories = {c["code"]: uuid.UUID(c["id"]) for c in service.list_categories(db, actor)}
    items = _catalogue_codes(db) if kind == "project_lines" else {}
    accepted: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    seen: set[str] = set()
    for number, row in table:
        try:
            if kind == "items":
                clean = _check_item_row(db, row, categories, seen)
                service.validate_item_fields(clean)
            else:
                clean = _check_line_row(db, row, items, seen)
                service.validate_line_fields(clean)
        except (service.InvalidMaterial, LookupError) as exc:
            if len(errors) < MAX_ERRORS:
                errors.append(
                    {"row": number, "item_code": row.get("item_code", ""), "problem": str(exc)}
                )
            continue
        seen.add(clean["item_code"])
        accepted.append(clean)

    document_id = _keep_the_file(db, actor, filename=filename, data=data)
    new_id = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO material_imports (id, org_id, kind, project_id, document_id, filename,"
            " rows_total, rows_accepted, rows_rejected, errors, accepted_rows, created_by)"
            " VALUES (:id, :o, :kind, :p, :doc, :name, :total, :ok, :bad,"
            " CAST(:errors AS jsonb), CAST(:rows AS jsonb), :by)"
        ),
        {
            "id": new_id,
            "o": actor.org_id,
            "kind": kind,
            "p": project_id,
            "doc": document_id,
            "name": filename[:200],
            "total": len(table),
            "ok": len(accepted),
            "bad": len(table) - len(accepted),
            "errors": json.dumps(errors),
            "rows": json.dumps(accepted),
            "by": actor.user_id,
        },
    )
    service._audit(
        db,
        actor,
        "materials.import_checked",
        new_id,
        {
            "kind": kind,
            "filename": filename[:200],
            "accepted": len(accepted),
            "rejected": len(table) - len(accepted),
        },
    )
    return get(db, new_id)


def _catalogue_codes(db: Session) -> dict[str, uuid.UUID]:
    rows = db.execute(
        text("SELECT item_code, id FROM material_items WHERE org_id = app_current_org()")
    ).all()
    return {r.item_code: r.id for r in rows}


def _keep_the_file(
    db: Session, actor: Principal, *, filename: str, data: bytes
) -> uuid.UUID | None:
    """Keep a copy of the uploaded sheet through the documents module.

    If the file type is refused there, the check still returns its report; the import simply
    has no stored copy, and the reason is in the report.
    """
    try:
        meta = store(
            db,
            org_id=actor.org_id,
            owner_module=MODULE,
            purpose=PURPOSE,
            filename=filename,
            data=data,
            subject=("material_import", str(actor.org_id)),
            uploaded_by=actor.user_id,
        )
    except InvalidDocument:
        return None
    return meta.id


def _view(row: Any) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "kind": row["kind"],
        "project_id": str(row["project_id"]) if row["project_id"] else None,
        "document_id": str(row["document_id"]) if row["document_id"] else None,
        "filename": row["filename"],
        "status": row["status"],
        "rows_total": row["rows_total"],
        "rows_accepted": row["rows_accepted"],
        "rows_rejected": row["rows_rejected"],
        "errors": list(row["errors"]),
        "accepted_rows": list(row["accepted_rows"]),
        "created_at": row["created_at"],
        "created_by": str(row["created_by"]) if row["created_by"] else None,
        "decided_at": row["decided_at"],
        "decided_by": str(row["decided_by"]) if row["decided_by"] else None,
    }


def get(db: Session, import_id: uuid.UUID, *, deciding: bool = False) -> dict[str, Any]:
    """One upload. `deciding` holds it until the end of the transaction, so that a second
    person's decision waits, and then finds that it was already decided."""
    lock = " FOR UPDATE" if deciding else ""
    row = (
        db.execute(
            text(
                f"SELECT {FIELDS} FROM material_imports"  # noqa: S608 - fixed column list
                f" WHERE id = :id AND org_id = app_current_org(){lock}"
            ),
            {"id": import_id},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise LookupError("import not found")
    return _view(row)


def recent(db: Session, *, limit: int = 20) -> list[dict[str, Any]]:
    rows = (
        db.execute(
            text(
                f"SELECT {FIELDS} FROM material_imports"  # noqa: S608 - fixed column list
                " WHERE org_id = app_current_org() ORDER BY created_at DESC, id DESC LIMIT :n"
            ),
            {"n": max(1, min(limit, 100))},
        )
        .mappings()
        .all()
    )
    return [_view(r) for r in rows]


def confirm(db: Session, actor: Principal, import_id: uuid.UUID) -> dict[str, Any]:
    """Step 2: apply the rows that passed. An import is decided only once."""
    record = get(db, import_id, deciding=True)
    if record["status"] != "checked":
        raise service.InvalidMaterial(f"this import was already {record['status']}")
    if record["kind"] == "project_lines":
        project_id = uuid.UUID(str(record["project_id"]))
        service.ensure_project(db, actor, project_id)

    applied = 0
    for row in record["accepted_rows"]:
        if record["kind"] == "items":
            service.create_item(
                db,
                actor,
                item_code=row["item_code"],
                description=row["description"],
                uom=row["uom"],
                specification=row["specification"],
                category_id=uuid.UUID(row["category_id"]) if row["category_id"] else None,
                hsn_code=row["hsn_code"],
                approved_brands=row["approved_brands"],
                audit=False,  # one history entry for the whole import, below
                source="import",  # the event says which upload it came from
                source_ref=str(import_id),
            )
        else:
            service.set_project_line(
                db,
                actor,
                project_id=uuid.UUID(str(record["project_id"])),
                item_id=uuid.UUID(row["item_id"]),
                tender_rate_paise=row["tender_rate_paise"],
                capex_rate_paise=row["capex_rate_paise"],
                benchmark_rate_paise=row["benchmark_rate_paise"],
                approved_qty=row["approved_qty"],
                source="import",
                source_ref=str(import_id),
                audit=False,
            )
        applied += 1

    _decide(db, actor, import_id, "applied")
    service._audit(
        db,
        actor,
        "materials.import_applied",
        import_id,
        {"kind": record["kind"], "applied": applied, "rejected": record["rows_rejected"]},
    )
    return get(db, import_id)


def cancel(db: Session, actor: Principal, import_id: uuid.UUID) -> dict[str, Any]:
    """Throw the import away. Nothing was applied, so nothing has to be undone."""
    record = get(db, import_id, deciding=True)
    if record["status"] != "checked":
        raise service.InvalidMaterial(f"this import was already {record['status']}")
    _decide(db, actor, import_id, "cancelled")
    service._audit(db, actor, "materials.import_cancelled", import_id, {"kind": record["kind"]})
    return get(db, import_id)


def _decide(db: Session, actor: Principal, import_id: uuid.UUID, status: str) -> None:
    db.execute(
        text(
            "UPDATE material_imports SET status = :s, decided_at = now(), decided_by = :by,"
            " accepted_rows = '[]'::jsonb WHERE id = :id AND org_id = app_current_org()"
        ),
        {"s": status, "by": actor.user_id, "id": import_id},
    )
