"""A BOQ from its upload to a project, and what each of its lines may cost.

    draft      a file is read, a person checks every line, sets the margin (jsonb, one row)
    project    the checked draft becomes a project: lines are kept for good, and what has to
               be bought is worked out with the most that may be paid for each item
    costing    a person's own costs, staff, base rates and contract terms, and the figures
               that follow from them

Every figure is worked out from the lines when it is asked for; only what a person typed and
what has to be bought are stored. Whenever the lines, the norms or the rules change, the items
to buy are worked out again and the Masters are told (`costing.items_changed`).
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotAvailable
from app.core.events import publish
from app.core.money import to_paise
from app.core.principal import Principal
from app.core.sheets import InvalidSheet, read_workbook
from app.integrations.parsing.text import InvalidDocument as Unreadable
from app.integrations.parsing.text import read_pdf
from app.modules.capex.public import create_from_items, set_plan_value
from app.modules.costing import engine, norms, reader
from app.platform.audit.public import record
from app.platform.documents.public import InvalidDocument, store
from app.platform.projects.public import ProjectInfo, require_visible
from app.platform.projects.public import get as get_project

MODULE = "costing"
CAPABILITY = "costing.control"
ITEMS_CHANGED = "costing.items_changed"
_JSON = {"staff", "establishment", "base_rates", "contract"}
THREE = Decimal("0.001")
PERCENTS = ("overhead_percent", "establishment_percent", "margin_percent")
# A starting point a person changes, from the approved design. Rupees a month, as paise.
STAFF = [
    {"role": "Project manager", "people": 1, "monthly_paise": 150_000_00},
    {"role": "Site engineers", "people": 3, "monthly_paise": 55_000_00},
    {"role": "Procurement and stores", "people": 2, "monthly_paise": 38_000_00},
    {"role": "Safety and quality", "people": 1, "monthly_paise": 45_000_00},
    {"role": "Accounts and admin", "people": 1, "monthly_paise": 30_000_00},
]
ESTABLISHMENT = [
    {"head": "Site office and utilities", "monthly_paise": 60_000_00},
    {"head": "Stores, security and camp", "monthly_paise": 55_000_00},
    {"head": "Vehicles and travel", "monthly_paise": 45_000_00},
]
CONTRACT = {
    "retention_percent": "5",
    "payment_days": "30",
    "vendor_credit_days": "30",
    "advance_percent": "0",
    "guarantee_percent": "10",
    "damages_percent_per_week": "1",
    "damages_max_percent": "10",
}


def _quantity(value: Any) -> Decimal:
    return Decimal(str(value)).quantize(THREE)


def _plain(value: Decimal) -> str:
    return f"{value.normalize():f}"


def _audit(db: Session, actor: Principal, action: str, project_id: uuid.UUID, **data: Any) -> None:
    record(
        db,
        org_id=actor.org_id,
        action=f"{MODULE}.{action}",
        actor_user_id=actor.user_id,
        subject_type="project",
        subject_id=str(project_id),
        data=data,
    )


# -- reading a file ---------------------------------------------------------------------------


def read_file(data: bytes, filename: str) -> dict[str, Any]:
    """Excel, CSV, a PDF with text in it, or plain text."""
    try:
        if data.startswith(b"%PDF-"):
            parsed = read_pdf(data)
            lines = [line for f in parsed.fragments for line in f.text.splitlines()]
            if not any(x.strip() for x in lines):
                raise Conflict(
                    "this PDF is a scan with no readable text; upload the Excel file, or paste"
                    " the BOQ as text"
                )
            found = reader.read_text_lines(lines)
        elif data[:2] == b"PK" or filename.lower().endswith(".csv"):
            found = reader.read_sheets(read_workbook(data))
        elif data[:4] == b"\xd0\xcf\x11\xe0":
            raise Conflict(
                "this is an old Excel file (.xls); open it and save it as .xlsx, then upload it"
            )
        else:
            found = reader.read_text_lines(data.decode("utf-8-sig").splitlines())
    except (InvalidSheet, Unreadable, ValueError) as exc:
        if isinstance(exc, UnicodeDecodeError):
            raise Conflict("upload an Excel, CSV or PDF file") from exc
        raise Conflict(str(exc)) from exc
    return _with_lines(found)


def read_pasted(words: str) -> dict[str, Any]:
    try:
        return _with_lines(reader.read_text_lines(words.splitlines()))
    except ValueError as exc:
        raise Conflict(str(exc)) from exc


def _with_lines(found: dict[str, Any]) -> dict[str, Any]:
    if not found["lines"]:
        raise Conflict(
            "no BOQ lines were found; the file needs a heading row with description, unit and"
            " quantity, or paste the lines as text"
        )
    for i, line in enumerate(found["lines"]):
        line["id"] = str(i + 1)
    return found


# -- drafts -----------------------------------------------------------------------------------


def _packed(lines: list[dict[str, Any]]) -> str:
    return json.dumps([{**x, "quantity": str(x["quantity"])} for x in lines])


def start(
    db: Session,
    actor: Principal,
    *,
    filename: str,
    data: bytes | None = None,
    pasted: str | None = None,
) -> dict[str, Any]:
    """Read a file (or pasted text) into a new draft. The file itself is kept with it."""
    found = read_file(data, filename) if data is not None else read_pasted(pasted or "")
    draft_id = uuid.uuid4()
    document_id = None
    if data is not None:
        document_id = keep_file(db, actor, filename, data, ("costing_draft", str(draft_id)))
    db.execute(
        text(
            "INSERT INTO costing_drafts (id, org_id, filename, document_id, document_type,"
            " lines, checks, terms, sheets, created_by) VALUES (:id, :o, :f, :doc, :type,"
            " CAST(:lines AS jsonb), CAST(:checks AS jsonb), CAST(:terms AS jsonb),"
            " CAST(:sheets AS jsonb), :by)"
        ),
        {
            "id": draft_id,
            "o": actor.org_id,
            "f": filename[:255],
            "doc": document_id,
            "type": found["document_type"],
            "lines": _packed(found["lines"]),
            "checks": json.dumps(found["checks"]),
            "terms": json.dumps(found["terms"]),
            "sheets": json.dumps(found["sheets"]),
            "by": actor.user_id,
        },
    )
    return draft(db, actor, draft_id)


def keep_file(
    db: Session, actor: Principal, filename: str, data: bytes, subject: tuple[str, str]
) -> uuid.UUID:
    try:
        return store(
            db,
            org_id=actor.org_id,
            owner_module=MODULE,
            purpose="boq",
            filename=filename,
            data=data,
            subject=subject,
            uploaded_by=actor.user_id,
        ).id
    except InvalidDocument as exc:
        raise Conflict(str(exc)) from exc


def _draft_row(db: Session, draft_id: uuid.UUID, *, lock: bool = False) -> Any:
    sql = "SELECT * FROM costing_drafts WHERE id = :id"
    if lock:
        sql += " FOR UPDATE"
    row = db.execute(text(sql), {"id": draft_id}).one_or_none()
    if row is None:
        raise NotAvailable()
    if lock and row.project_id is not None:
        raise Conflict("this BOQ is already a project")
    return row


def _unpacked(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{**x, "quantity": Decimal(x["quantity"])} for x in rows]


def _percents(row: Any) -> dict[str, str]:
    return {name: _plain(getattr(row, name)) for name in PERCENTS}


def drafts(db: Session) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            "SELECT id, filename, document_type, jsonb_array_length(lines) AS lines, created_by,"
            " updated_at FROM costing_drafts WHERE project_id IS NULL"
            " ORDER BY updated_at DESC LIMIT 50"
        )
    ).mappings()
    return [{**r, "id": str(r["id"]), "created_by": str(r["created_by"])} for r in rows]


def draft(db: Session, actor: Principal, draft_id: uuid.UUID) -> dict[str, Any]:
    row = _draft_row(db, draft_id)
    lines = _unpacked(row.lines)
    settings = _percents(row)
    figures = engine.totals(lines, settings, norms.applied(db))
    return {
        "id": str(row.id),
        "filename": row.filename,
        "document_id": str(row.document_id) if row.document_id else None,
        "document_type": row.document_type,
        "checks": row.checks,
        "terms": row.terms,
        "sheets": row.sheets,
        **settings,
        "project_id": str(row.project_id) if row.project_id else None,
        "lines": [_line_view(x) for x in lines],
        "totals": figures,
        "file_value_paise": sum(x["amount_paise"] for x in lines if x["included"]),
        "suggested": _suggested(row.filename, lines, figures["value_paise"]),
    }


def _suggested(filename: str, lines: list[dict[str, Any]], value: int) -> dict[str, Any]:
    name = re.sub(r"[_-]+", " ", re.sub(r"\.[a-z]+$", "", filename, flags=re.I)).strip()[:70]
    other = sum(x["trade"] != "Civil" for x in lines)
    return {
        "name": name,
        "business_model": "epc" if other > len(lines) / 2 else "civil_infrastructure",
        "duration_months": 18 if value > 5_00_00_000_00 else 9 if value > 50_00_000_00 else 4,
    }


def _line_view(line: dict[str, Any]) -> dict[str, Any]:
    out = {
        k: line.get(k)
        for k in (
            "id", "sheet", "row", "code", "section", "parent", "name", "description", "unit",
            "rate_paise", "line_type", "trade", "free_issue", "rate_only", "included", "makes",
            "flags", "check", "rate_alt_paise", "alternative", "margin_percent",
            "consumables_paise",
        )
    }  # fmt: skip
    return {**out, "quantity": _plain(line["quantity"])}


_EDITS = ("included", "unit", "quantity", "rate_paise", "line_type", "trade")


def change_draft_lines(
    db: Session, actor: Principal, draft_id: uuid.UUID, changes: list[dict[str, Any]]
) -> dict[str, Any]:
    row = _draft_row(db, draft_id, lock=True)
    lines = _unpacked(row.lines)
    by_id = {x["id"]: x for x in lines}
    for change in changes:
        line = by_id.get(str(change["id"]))
        if line is None:
            raise Conflict("one of these lines is not in this BOQ")
        line.update({k: change[k] for k in _EDITS if change.get(k) is not None})
        if change.get("quantity") is not None or change.get("rate_paise") is not None:
            line["amount_paise"] = to_paise(line["quantity"] * line["rate_paise"])
            line["rate_only"] = False
            settled = {reader.AMOUNT_DIFFERS, reader.RATE_ONLY}
            if line["quantity"] > 0:
                settled.add(reader.NO_QUANTITY)
            if line["rate_paise"] > 0:
                settled.add(reader.NO_RATE)
            line["flags"] = [f for f in line["flags"] if f not in settled]
            line["check"] = bool(line["flags"])
    _save_draft(db, draft_id, lines, row.checks)
    return draft(db, actor, draft_id)


def use_rate_sheet(db: Session, actor: Principal, draft_id: uuid.UUID) -> dict[str, Any]:
    """Where the file's own rate working shows another BOQ rate, take that one."""
    row = _draft_row(db, draft_id, lock=True)
    lines = _unpacked(row.lines)
    for line in lines:
        if line.get("rate_alt_paise"):
            line["rate_paise"] = line["rate_alt_paise"]
            line["amount_paise"] = to_paise(line["quantity"] * line["rate_paise"])
            line["rate_alt_paise"] = None
            line["flags"] = [
                f for f in line["flags"] if not re.search("Rate working|below material", f)
            ] + ["Rate taken from rate sheet"]
    _save_draft(db, draft_id, lines, [c for c in row.checks if c["kind"] not in ("rate", "loss")])
    return draft(db, actor, draft_id)


def _save_draft(
    db: Session, draft_id: uuid.UUID, lines: list[dict[str, Any]], checks: list[Any]
) -> None:
    db.execute(
        text(
            "UPDATE costing_drafts SET lines = CAST(:l AS jsonb), checks = CAST(:c AS jsonb),"
            " updated_at = now() WHERE id = :id"
        ),
        {"l": _packed(lines), "c": json.dumps(checks), "id": draft_id},
    )


def set_draft_percents(
    db: Session, actor: Principal, draft_id: uuid.UUID, values: dict[str, Decimal]
) -> dict[str, Any]:
    _draft_row(db, draft_id, lock=True)
    _set(db, "costing_drafts", "id", draft_id, {k: values[k] for k in PERCENTS if k in values})
    return draft(db, actor, draft_id)


def drop_draft(db: Session, draft_id: uuid.UUID) -> None:
    _draft_row(db, draft_id, lock=True)
    db.execute(text("DELETE FROM costing_drafts WHERE id = :id"), {"id": draft_id})


def _set(db: Session, table: str, key: str, value: uuid.UUID, changes: dict[str, Any]) -> None:
    """Update the named columns. Every name comes from this module, never from a request."""
    if not changes:
        return
    sets = ", ".join(f"{k} = CAST(:{k} AS jsonb)" if k in _JSON else f"{k} = :{k}" for k in changes)
    db.execute(
        text(f"UPDATE {table} SET {sets}, updated_at = now() WHERE {key} = :key"),  # noqa: S608
        {**changes, "key": value},
    )


# -- the project ------------------------------------------------------------------------------


def create(
    db: Session,
    actor: Principal,
    draft_id: uuid.UUID,
    *,
    code: str,
    name: str,
    business_model: str,
    duration_months: int,
    start_date: date,
    client: str | None = None,
    state: str | None = None,
    location: str | None = None,
) -> dict[str, Any]:
    """The checked draft becomes a project, with its CAPEX plan, its departments and every
    item to buy. Nothing is half made: one refusal undoes all of it."""
    row = _draft_row(db, draft_id, lock=True)
    lines = [{**x, "id": str(uuid.uuid4())} for x in _unpacked(row.lines)]
    if not engine.counted(lines):
        raise Conflict("tick at least one line that has a quantity")
    settings, in_force = _percents(row), norms.applied(db)
    items = _numbered(engine.to_buy(lines, settings, in_force), code.strip(), [])
    wanted = [i for i in items if i["quantity"] > 0]
    figures = engine.totals(lines, settings, in_force)
    plan = create_from_items(
        db,
        actor,
        fields={
            "code": code.strip(),
            "name": name.strip(),
            "business_model": business_model,
            "client": client,
            "contract_value_paise": figures["value_paise"],
            "duration_months": duration_months,
            "start_date": start_date,
            "state": state,
            "location": location,
        },
        departments=_departments(wanted),
        items=[_master_line(i) for i in wanted],
    )
    project_id = uuid.UUID(plan["project_id"])
    db.execute(
        text("UPDATE costing_drafts SET project_id = :p, updated_at = now() WHERE id = :id"),
        {"p": project_id, "id": draft_id},
    )
    db.execute(
        text(
            "INSERT INTO costing_boqs (id, org_id, project_id, draft_id, filename,"
            " document_type, checks, terms, overhead_percent, establishment_percent,"
            " margin_percent, staff, establishment, contract, months, created_by)"
            " SELECT :id, org_id, :p, id, filename, document_type, checks, terms,"
            " overhead_percent, establishment_percent, margin_percent, CAST(:staff AS jsonb),"
            " CAST(:est AS jsonb), CAST(:contract AS jsonb), :months, :by"
            " FROM costing_drafts WHERE id = :d"
        ),
        {
            "id": uuid.uuid4(),
            "p": project_id,
            "d": draft_id,
            "staff": json.dumps(STAFF),
            "est": json.dumps(ESTABLISHMENT),
            "contract": json.dumps(_terms_read(row.terms)),
            "months": duration_months,
            "by": actor.user_id,
        },
    )
    for position, line in enumerate(lines):
        insert_line(db, actor, project_id, line, position)
    _store_items(db, actor, project_id, items)
    _audit(
        db,
        actor,
        "project_created",
        project_id,
        file=row.filename,
        lines=figures["counts"]["lines"],
        items=len(items),
        value_paise=figures["value_paise"],
    )
    return {"project_id": str(project_id), "items": len(items), **plan}


def _departments(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Civil, Mechanical and Electrical, each with the share of the budget its items have.
    A project with no value yet starts at the design's 60, 20 and 20 %."""
    value = {"Civil": 0, "Mechanical": 0, "Electrical": 0}
    for item in items:
        where = "Mechanical" if item["trade"] == "Plumbing" else item["trade"]
        value[where] += to_paise(item["quantity"] * item["limit_rate_paise"])
    total = sum(value.values())
    if not total:
        shares = {"Civil": 6000, "Mechanical": 2000, "Electrical": 2000}
    else:
        shares = {k: v * 10_000 // total for k, v in value.items() if v}
        biggest = max(shares, key=lambda k: shares[k])
        shares[biggest] += 10_000 - sum(shares.values())
    return [{"name": k, "capex_share_bp": v} for k, v in shares.items()]


def _numbered(
    items: list[dict[str, Any]], code: str, known: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """A suggested code for every item: the project's own, M for what is bought and S for
    work. It becomes a code of the Master only when a person adds the item there."""
    codes = {k["item_key"]: k["code"] for k in known}
    last = {"M": 0, "S": 0}
    for existing in codes.values():
        letter, serial = existing.rsplit("-", 1)[1][0], existing.rsplit("-", 1)[1][1:]
        last[letter] = max(last[letter], int(serial))
    for item in items:
        item["quantity"] = _quantity(item["quantity"])
        item["description"] = item["description"][:300]
        item["unit"] = item["unit"][:16]
        if item["key"] in codes:
            item["code"] = codes[item["key"]]
            continue
        letter = "S" if item["kind"] in (engine.LABOUR, engine.SUBCONTRACT) else "M"
        last[letter] += 1
        item["code"] = f"{code[:30]}-{letter}{last[letter]:03d}"
    return items


def _master_line(item: dict[str, Any]) -> dict[str, Any]:
    service = item["kind"] in (engine.LABOUR, engine.SUBCONTRACT)
    return {
        "item_code": item["code"],
        "description": item["description"],
        "line_type": "service" if service else "material",
        "uom": item["unit"],
        "category": item["category"],
        "quantity": str(item["quantity"]),
        "tender_rate_paise": item["limit_rate_paise"],
        "capex_rate_paise": item["limit_rate_paise"],
    }


_LINE_COLUMNS = (
    "sheet", "code", "section", "parent", "name", "description", "unit", "quantity",
    "rate_paise", "line_type", "trade", "free_issue", "rate_only", "included", "makes", "flags",
    "material_paise", "labour_paise", "cost_source", "consumables_paise", "margin_percent",
)  # fmt: skip
_LIMITS = {"sheet": 120, "code": 60, "section": 300, "unit": 24, "cost_source": 40}


def insert_line(
    db: Session, actor: Principal, project_id: uuid.UUID, line: dict[str, Any], position: int
) -> None:
    values = {k: line.get(k) for k in _LINE_COLUMNS}
    for name, most in _LIMITS.items():
        values[name] = str(values[name] or "")[:most]
    values["makes"], values["flags"] = json.dumps(values["makes"]), json.dumps(values["flags"])
    values["quantity"] = _quantity(values["quantity"])
    columns = ", ".join(_LINE_COLUMNS)
    marks = ", ".join(
        f"CAST(:{c} AS jsonb)" if c in ("makes", "flags") else f":{c}" for c in _LINE_COLUMNS
    )
    db.execute(
        text(
            f"INSERT INTO costing_lines (id, org_id, project_id, position, updated_by, {columns})"  # noqa: S608
            f" VALUES (:id, :o, :p, :pos, :by, {marks})"
        ),
        {
            **values,
            "id": uuid.UUID(line["id"]),
            "o": actor.org_id,
            "p": project_id,
            "pos": position,
            "by": actor.user_id,
        },
    )


_RETENTION = (r"retention\D{0,30}?(\d+(?:\.\d+)?)\s*%", r"(\d+(?:\.\d+)?)\s*% (?:per bill|towards)")
_DAYS = (r"(\d+) credit days", r"within (\d+) days")
_GUARANTEE = (r"(\d+(?:\.\d+)?)\s*% of contract value", r"guarant?ee?\s*(\d+)\s*%")


def _terms_read(terms: list[dict[str, str]]) -> dict[str, str]:
    """The contract figures the document states; the rest start at the usual ones."""
    words = " ".join(t["text"] for t in terms)
    out = dict(CONTRACT)
    for name, patterns in (
        ("retention_percent", _RETENTION),
        ("payment_days", _DAYS),
        ("guarantee_percent", _GUARANTEE),
    ):
        for pattern in patterns:
            if found := re.search(pattern, words, re.I):
                out[name] = found[1]
                break
    return out


# -- what has been kept -------------------------------------------------------------------------


def _boq(db: Session, project_id: uuid.UUID, *, lock: bool = False) -> Any:
    sql = "SELECT * FROM costing_boqs WHERE project_id = :p"
    if lock:
        sql += " FOR UPDATE"
    row = db.execute(text(sql), {"p": project_id}).one_or_none()
    if row is None:
        raise Conflict("this project was not created from a BOQ, so there is nothing to cost")
    return row


def has_boq(db: Session, project_id: uuid.UUID) -> bool:
    return (
        db.scalar(text("SELECT 1 FROM costing_boqs WHERE project_id = :p"), {"p": project_id})
        is not None
    )


def with_boq(db: Session, actor: Principal) -> list[dict[str, Any]]:
    """The projects this person may see that came from a BOQ."""
    rows = db.scalars(text("SELECT project_id FROM costing_boqs ORDER BY created_at DESC")).all()
    out = []
    for project_id in rows:
        try:
            p = require_visible(db, actor, project_id)
        except NotAvailable:
            continue
        out.append({"id": str(p.id), "code": p.code, "name": p.name})
    return out


def lines_of(db: Session, project_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = db.execute(
        text("SELECT * FROM costing_lines WHERE project_id = :p ORDER BY position"),
        {"p": project_id},
    ).mappings()
    return [{**r, "id": str(r["id"])} for r in rows]


def items_of(db: Session, project_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = db.execute(
        text("SELECT * FROM costing_items WHERE project_id = :p ORDER BY code"),
        {"p": project_id},
    ).mappings()
    return [dict(r) for r in rows]


def _store_items(
    db: Session, actor: Principal, project_id: uuid.UUID, items: list[dict[str, Any]]
) -> None:
    for item in items:
        db.execute(
            text(
                "INSERT INTO costing_items (id, org_id, project_id, item_key, kind, code,"
                " description, unit, category, trade, quantity, limit_rate_paise, line_ids,"
                " makes) VALUES (:id, :o, :p, :key, :kind, :code, :description, :unit,"
                " :category, :trade, :quantity, :limit_rate_paise, CAST(:lines AS uuid[]),"
                " CAST(:makes AS jsonb)) ON CONFLICT (project_id, item_key) DO UPDATE SET"
                " quantity = :quantity, limit_rate_paise = :limit_rate_paise,"
                " line_ids = CAST(:lines AS uuid[]), makes = CAST(:makes AS jsonb),"
                " updated_at = now()"
            ),
            {
                **{k: v for k, v in item.items() if k not in ("value", "lines", "makes")},
                "id": uuid.uuid4(),
                "o": actor.org_id,
                "p": project_id,
                "lines": item["lines"],
                "makes": json.dumps(item["makes"]),
            },
        )


def refresh(db: Session, actor: Principal, project_id: uuid.UUID) -> int:
    """Work the items to buy out again. What changed goes to the Masters, and the plan takes
    the new total. Returns how many items changed."""
    boq = _boq(db, project_id, lock=True)
    project = get_project(db, project_id)
    if project is None:
        raise NotAvailable()
    before = {i["item_key"]: i for i in items_of(db, project_id)}
    wanted = _numbered(
        engine.to_buy(lines_of(db, project_id), _percents(boq), norms.applied(db)),
        project.code,
        list(before.values()),
    )
    now = {i["key"]: i for i in wanted}
    changed = [
        i
        for i in wanted
        if i["key"] not in before
        or before[i["key"]]["quantity"] != i["quantity"]
        or before[i["key"]]["limit_rate_paise"] != i["limit_rate_paise"]
    ]
    gone = [
        {**i, "key": k, "quantity": Decimal(0), "lines": [], "makes": []}
        for k, i in before.items()
        if k not in now and i["quantity"] > 0
    ]
    _store_items(db, actor, project_id, [*wanted, *gone])
    total = sum(to_paise(i["quantity"] * i["limit_rate_paise"]) for i in wanted)
    set_plan_value(db, actor, project_id, total)
    if changed or gone:
        publish(
            db,
            org_id=actor.org_id,
            module=MODULE,
            event_type=ITEMS_CHANGED,
            version=1,
            payload={
                "project_id": str(project_id),
                "boq_id": str(boq.id),
                "changed_by": str(actor.user_id),
                "lines": [
                    {**_master_line(i), "line_ref": str(uuid.uuid4())} for i in [*changed, *gone]
                ],
            },
        )
    return len(changed) + len(gone)


def refresh_all(db: Session, actor: Principal) -> int:
    """A norm or a rule is the company's, so it changes every project that has a BOQ."""
    projects = db.scalars(
        text("SELECT b.project_id FROM costing_boqs b ORDER BY b.project_id")
    ).all()
    for project_id in projects:
        project = get_project(db, project_id)
        if project is not None and project.status != "closed":
            refresh(db, actor, project_id)
    return len(projects)


# -- cost and margin ----------------------------------------------------------------------------


def _line_costed(
    line: dict[str, Any], settings: dict[str, Any], in_force: list[dict[str, Any]]
) -> dict[str, Any]:
    k = engine.cost(line, settings, in_force)
    return {
        **_line_view(line),
        "check": bool(line["flags"]),
        "margin_percent": _plain(line["margin_percent"])
        if line["margin_percent"] is not None
        else None,
        "material_paise": to_paise(k["material"]),
        "labour_paise": to_paise(k["labour"]),
        "consumables_cost_paise": to_paise(k["consumables"]),
        "overheads_paise": to_paise(k["direct"] * (k["up"] - 1)),
        "cost_paise": to_paise(k["direct"] * k["up"]),
        "quote_paise": to_paise(k["full"]),
        "most_paise": to_paise(k["most"]),
        "target_percent": _plain(k["margin_percent"]),
        "margin_got_percent": engine.one_place(k["got_percent"]),
        "cost_from": k["source"],
        "estimated": not k["firm"],
        "status": k["status"],
        "uses": [
            {
                "item": h["item"],
                "unit": h["item_unit"],
                "per_unit": _plain(h["per"]),
                "total": _plain(_quantity(h["per"] * line["quantity"])),
                "kind": h["kind"],
            }
            for h in k["hits"]
            if h["kind"] != "waste"
        ],
    }


def costing(db: Session, actor: Principal, project_id: uuid.UUID) -> dict[str, Any]:
    """Everything the Cost & Margin Control screen shows for one project."""
    project = require_visible(db, actor, project_id)
    boq = _boq(db, project_id)
    lines, settings, in_force = lines_of(db, project_id), _percents(boq), norms.applied(db)
    figures = engine.totals(lines, settings, in_force)
    return {
        "project": {"id": str(project.id), "code": project.code, "name": project.name},
        "filename": boq.filename,
        "document_type": boq.document_type,
        "checks": boq.checks,
        "terms": boq.terms,
        "months": boq.months,
        **settings,
        "totals": figures,
        "lines": [_line_costed(x, settings, in_force) for x in engine.counted(lines)],
        "items": [_item_view(i) for i in items_of(db, project_id) if i["quantity"] > 0],
        "staff": _staff(boq, figures),
        "base_rates": _base_rates(boq, lines, settings, in_force),
        "contract": _contract(boq, figures),
    }


def _item_view(item: dict[str, Any]) -> dict[str, Any]:
    return {
        **{
            k: item[k]
            for k in ("kind", "code", "description", "unit", "category", "trade", "makes")
        },
        "id": str(item["id"]),
        "line_ids": [str(x) for x in item["line_ids"]],
        "quantity": _plain(item["quantity"]),
        "limit_rate_paise": item["limit_rate_paise"],
        "limit_value_paise": to_paise(item["quantity"] * item["limit_rate_paise"]),
    }


def _staff(boq: Any, figures: dict[str, Any]) -> dict[str, Any]:
    staff = sum(s["people"] * s["monthly_paise"] for s in boq.staff) * boq.months
    site = sum(s["monthly_paise"] for s in boq.establishment) * boq.months
    recovered = figures["overhead_paise"] + figures["establishment_paise"]
    return {
        "staff": boq.staff,
        "establishment": boq.establishment,
        "staff_budget_paise": staff,
        "establishment_budget_paise": site,
        "staff_spent_paise": boq.staff_spent_paise,
        "establishment_spent_paise": boq.establishment_spent_paise,
        "recovered_paise": recovered,
        "left_paise": recovered - staff - site,
    }


def _base_rates(
    boq: Any, lines: list[dict[str, Any]], settings: dict[str, Any], in_force: list[dict[str, Any]]
) -> dict[str, Any]:
    """The materials a contract usually names a base rate for: what the BOQ needs of each, the
    rate in the tender and today's, and what the difference does to the profit."""
    need: dict[str, dict[str, Any]] = {}
    for line in engine.counted(lines):
        for h in engine.cost(line, settings, in_force)["hits"]:
            if h["kind"] != "main":
                continue
            name = re.sub(r" \(incl.*\)", "", h["item"])
            entry = need.setdefault(
                name, {"unit": h["item_unit"], "quantity": Decimal(0), "norm": h["rate_paise"]}
            )
            entry["quantity"] += h["per"] * line["quantity"]
    rows, effect = [], 0
    for name, entry in need.items():
        kept = boq.base_rates.get(name, {})
        base = kept.get("base_paise", entry["norm"])
        now = kept.get("now_paise", base)
        cost = to_paise(entry["quantity"] * (now - base))
        effect += cost
        rows.append(
            {
                "material": name,
                "unit": entry["unit"],
                "quantity": _plain(_quantity(entry["quantity"])),
                "base_rate_paise": base,
                "market_rate_paise": now,
                "entered": bool(kept),
                "effect_paise": -cost,
            }
        )
    return {"rows": rows, "effect_paise": -effect}


def _contract(boq: Any, figures: dict[str, Any]) -> dict[str, Any]:
    terms = {**CONTRACT, **boq.contract}
    value, months = Decimal(figures["value_paise"]), Decimal(boq.months)
    at = {k: Decimal(v) for k, v in terms.items()}

    def share(name: str) -> int:
        return to_paise(value * at[name] / 100)

    # Money tied up: a month's cost, more when the client pays later than vendors are paid.
    gap = 1 + (at["payment_days"] - at["vendor_credit_days"]) / 30
    working = Decimal(figures["cost_paise"]) / months * gap - value * at["advance_percent"] / 100
    return {
        **terms,
        "monthly_bill_paise": to_paise(value / months),
        "retention_paise": share("retention_percent"),
        "guarantee_paise": share("guarantee_percent"),
        "week_late_paise": share("damages_percent_per_week"),
        "late_max_paise": share("damages_max_percent"),
        "working_money_paise": max(0, to_paise(working)),
    }


def set_line(
    db: Session,
    actor: Principal,
    project_id: uuid.UUID,
    line_id: uuid.UUID,
    changes: dict[str, Any],
) -> dict[str, Any]:
    """A person's own cost, margin, rate or way of buying for one line."""
    require_visible(db, actor, project_id)
    _boq(db, project_id, lock=True)
    before = db.execute(
        text("SELECT * FROM costing_lines WHERE id = :id AND project_id = :p"),
        {"id": line_id, "p": project_id},
    ).one_or_none()
    if before is None:
        raise NotAvailable()
    if "material_paise" in changes or "labour_paise" in changes:
        changes["cost_source"] = "Entered by hand"
        for name in ("material_paise", "labour_paise"):
            changes.setdefault(name, getattr(before, name) or 0)
    _set(db, "costing_lines", "id", line_id, {**changes, "updated_by": actor.user_id})
    refresh(db, actor, project_id)
    _audit(
        db,
        actor,
        "line_changed",
        project_id,
        line=before.code,
        changed={
            k: {"before": _json(getattr(before, k)), "after": _json(v)}
            for k, v in changes.items()
            if getattr(before, k) != v
        },
    )
    return costing(db, actor, project_id)


def _json(value: Any) -> Any:
    return _plain(value) if isinstance(value, Decimal) else value


def set_project(
    db: Session, actor: Principal, project_id: uuid.UUID, changes: dict[str, Any]
) -> dict[str, Any]:
    """Overheads and margin, staff, site costs, what was spent, base rates, contract terms."""
    require_visible(db, actor, project_id)
    boq = _boq(db, project_id, lock=True)
    values: dict[str, Any] = {}
    for name, value in changes.items():
        if name == "contract":
            values[name] = json.dumps({**boq.contract, **value})
        elif name == "base_rates":
            values[name] = json.dumps({**boq.base_rates, **value})
        elif name in ("staff", "establishment"):
            values[name] = json.dumps(value)
        else:
            values[name] = value
    _set(db, "costing_boqs", "project_id", project_id, values)
    if any(name in changes for name in PERCENTS):
        refresh(db, actor, project_id)
    _audit(db, actor, "settings_changed", project_id, changed=sorted(changes))
    return costing(db, actor, project_id)


# -- for other modules ------------------------------------------------------------------------


def boq_for(db: Session, actor: Principal, project_id: uuid.UUID) -> dict[str, Any] | None:
    """A project's lines with their planned cost, and what each needs: for client billing and
    the schedule. None when the project has no BOQ."""
    project: ProjectInfo = require_visible(db, actor, project_id)
    if not has_boq(db, project_id):
        return None
    boq = _boq(db, project_id)
    settings, in_force = _percents(boq), norms.applied(db)
    lines = engine.counted(lines_of(db, project_id))
    out = []
    for line in lines:
        k = engine.cost(line, settings, in_force)
        needs = engine.to_buy([line], settings, in_force)
        out.append(
            {
                "id": line["id"],
                "code": line["code"],
                "name": line["name"],
                "parent": line["parent"],
                "section": line["section"],
                "description": line["description"],
                "unit": line["unit"],
                "quantity": line["quantity"],
                "line_type": line["line_type"],
                "rate_paise": to_paise(k["rate"]),
                "cost_paise": to_paise(k["direct"] * k["up"]),
                "labour_paise": to_paise(k["labour"] or k["limit_labour"]),
                "needs": [
                    {
                        "key": n["key"],
                        "description": n["description"],
                        "unit": n["unit"],
                        "quantity": n["quantity"],
                        "category": n["category"],
                        "consumable": n["kind"] == engine.CONSUMABLE,
                    }
                    for n in needs
                    if n["kind"] in (engine.MATERIAL, engine.CONSUMABLE)
                ],
                "client_supplies": engine.client_supplies(line, k),
            }
        )
    return {
        "project": project,
        "months": boq.months,
        "value_paise": engine.totals(lines, settings, in_force)["value_paise"],
        "retention_percent": {**CONTRACT, **boq.contract}["retention_percent"],
        "lines": out,
        "codes": {i["item_key"]: i["code"] for i in items_of(db, project_id)},
    }


def percent(value: Any) -> Decimal:
    try:
        return Decimal(str(value))
    except InvalidOperation as exc:
        raise Conflict("that is not a percentage") from exc
