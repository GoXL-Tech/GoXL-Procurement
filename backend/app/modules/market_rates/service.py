"""Market Rate Intelligence: official price movement of construction materials.

Loading (Platform Administrator only): the Office of the Economic Adviser's monthly WPI file
("Monthly Index Files - From APR-2012 Onwards", an .xls), or the same table saved as CSV.
Columns COMM_NAME, COMM_CODE, COMM_WT, then one column per month named INDXmmyyyy. A preview
saves nothing; confirm keeps the months of the materials in `basket.BASKET`. Each monthly
file repeats the whole history with the provisional months revised, so the newest file still
in force is the one everyone reads. The same file twice: 409.

Reading (every company with the licence and `market_rates.view`): one card per material
(latest index, change on the month and over 12 months, the 12-month low and high), one
material's twelve months (the last twelve, or January-December of a chosen year), and a
twelve-month forecast.

The forecast is the price part of Past Data & Forecast's model (the prototype's
`Hist.forecast`): a straight line through the last 18 months, each forecast month held
between 85 % and 120 % of the latest figure. A statistical model, not a language model.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
import uuid
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotAvailable
from app.core.principal import Principal
from app.modules.market_rates.basket import BASKET, BY_CODE, GROUPS, SOURCES, WPI, Commodity
from app.platform.audit.public import record

MODULE = "market_rates"
CAPABILITY = "market_rates.intelligence"
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # an old-style Excel (.xls) file
MONTH_COLUMN = re.compile(r"^INDX(0[1-9]|1[0-2])(\d{4})$")
PROVISIONAL_MONTHS = 2
FORECAST_MONTHS = 12
TREND_MONTHS = 18
LOW, HIGH = 0.85, 1.2
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


class InvalidFile(ValueError):
    """The file is not the official monthly index file."""


# -- reading the official file ----------------------------------------------------------------


def _cell(value: Any) -> str:
    if isinstance(value, float):
        return repr(value) if value != int(value) else str(int(value))
    return str(value).strip()


def _rows(data: bytes) -> list[list[str]]:
    if not data:
        raise InvalidFile("the file is empty")
    if data[:8] == OLE_MAGIC:
        import xlrd  # type: ignore[import-untyped]  # the official file is an old .xls

        try:
            sheet = xlrd.open_workbook(file_contents=data, on_demand=True).sheet_by_index(0)
        except Exception as exc:
            raise InvalidFile("the Excel file cannot be read") from exc
        return [[_cell(v) for v in sheet.row_values(r)] for r in range(sheet.nrows)]
    try:
        body = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InvalidFile("the file is neither the official .xls nor a CSV") from exc
    return [[c.strip() for c in row] for row in csv.reader(io.StringIO(body))]


def parse_wpi(data: bytes) -> dict[str, Any]:
    """The basket's monthly figures from the official file, and what was not found."""
    rows = _rows(data)
    if not rows:
        raise InvalidFile("the file is empty")
    head = [h.upper() for h in rows[0]]
    if "COMM_CODE" not in head:
        raise InvalidFile("no COMM_CODE column: this is not the WPI monthly index file")
    code_at = head.index("COMM_CODE")
    months: list[tuple[int, date]] = []
    for i, h in enumerate(head):
        m = MONTH_COLUMN.match(h)
        if m:
            months.append((i, date(int(m.group(2)), int(m.group(1)), 1)))
    if not months:
        raise InvalidFile("no month columns (INDXmmyyyy): this is not the WPI monthly file")
    points: dict[str, dict[date, Decimal]] = {}
    for row in rows[1:]:
        if len(row) <= code_at:
            continue
        code = row[code_at].split(".")[0]
        if code not in BY_CODE or code in points:
            continue
        series: dict[date, Decimal] = {}
        for i, month in months:
            try:
                value = Decimal(row[i]) if i < len(row) and row[i] else None
            except InvalidOperation:
                value = None
            if value is not None and value > 0:
                series[month] = value.quantize(Decimal("0.1"))
        if series:
            points[code] = series
    if not points:
        raise InvalidFile("none of the followed materials is in the file")
    all_months = sorted({m for s in points.values() for m in s})
    return {
        "points": points,
        "first_month": all_months[0],
        "last_month": all_months[-1],
        "missing": [c.code for c in BASKET if c.code not in points],
    }


def _label(m: date) -> str:
    return f"{MONTHS[m.month - 1]} {m.year}"


def import_wpi(
    db: Session, actor: Principal, *, data: bytes, filename: str, confirm: bool
) -> dict[str, Any]:
    parsed = parse_wpi(data)
    sha = hashlib.sha256(data).digest()
    points: dict[str, dict[date, Decimal]] = parsed["points"]
    last = parsed["last_month"]
    out = {
        "source": WPI,
        "filename": filename,
        "first_month": parsed["first_month"],
        "last_month": last,
        "materials_found": len(points),
        "materials_missing": [{"code": c, "name": BY_CODE[c].name} for c in parsed["missing"]],
        "latest": [
            {"code": code, "name": BY_CODE[code].name, "month": last, "value": str(s.get(last))}
            for code, s in points.items()
        ],
        "saved": False,
    }
    if not confirm:
        return out
    if already_loaded(db, sha):
        raise Conflict("this file has already been loaded")
    import_id = save(
        db,
        parsed=parsed,
        sha=sha,
        filename=filename,
        org_id=actor.org_id,
        imported_by=actor.user_id,
    )
    return {**out, "saved": True, "import_id": import_id}


def already_loaded(db: Session, sha: bytes) -> bool:
    """The same file (by its SHA-256) was loaded before."""
    seen = db.execute(
        text("SELECT 1 FROM market_rate_imports WHERE source = :s AND sha256 = :h"),
        {"s": WPI, "h": sha},
    ).first()
    return seen is not None


def save(
    db: Session,
    *,
    parsed: dict[str, Any],
    sha: bytes,
    filename: str,
    org_id: uuid.UUID,
    imported_by: uuid.UUID | None,
    fetched_from: str | None = None,
) -> uuid.UUID:
    """Keep a parsed file: what every company reads from now on. `imported_by` is None and
    `fetched_from` is the address when the monthly download loaded it, not a person."""
    points: dict[str, dict[date, Decimal]] = parsed["points"]
    last = parsed["last_month"]
    import_id = uuid.uuid4()
    db.execute(
        text(
            "INSERT INTO market_rate_imports (id, source, sha256, filename, first_month,"
            " last_month, commodities, imported_by, fetched_from)"
            " VALUES (:id, :s, :h, :f, :a, :b, :n, :u, :url)"
        ),
        {
            "id": import_id,
            "s": WPI,
            "h": sha,
            "f": filename[:255],
            "a": parsed["first_month"],
            "b": last,
            "n": len(points),
            "u": imported_by,
            "url": fetched_from,
        },
    )
    db.execute(
        text(
            "INSERT INTO market_rate_points (import_id, commodity_code, month, value)"
            " VALUES (:i, :c, :m, :v)"
        ),
        [
            {"i": import_id, "c": code, "m": month, "v": value}
            for code, series in points.items()
            for month, value in series.items()
        ],
    )
    record(
        db,
        org_id=org_id,
        action="market_rates.imported",
        actor_user_id=imported_by,
        subject_type="market_rate_import",
        subject_id=str(import_id),
        data={
            "source": WPI,
            "filename": filename[:255],
            "last_month": last.isoformat(),
            **({"fetched_from": fetched_from} if fetched_from else {}),
        },
    )
    return import_id


def remove_import(db: Session, actor: Principal, import_id: uuid.UUID, reason: str) -> None:
    if not reason.strip():
        raise Conflict("a reason is needed")
    row = db.execute(
        text(
            "SELECT i.id, r.import_id AS removed FROM market_rate_imports i"
            " LEFT JOIN market_rate_import_removals r ON r.import_id = i.id WHERE i.id = :i"
        ),
        {"i": import_id},
    ).one_or_none()
    if row is None:
        raise NotAvailable()
    if row.removed is not None:
        raise Conflict("this file has already been taken out")
    db.execute(
        text(
            "INSERT INTO market_rate_import_removals (import_id, reason, removed_by)"
            " VALUES (:i, :r, :u)"
        ),
        {"i": import_id, "r": reason.strip()[:500], "u": actor.user_id},
    )
    record(
        db,
        org_id=actor.org_id,
        action="market_rates.import_removed",
        actor_user_id=actor.user_id,
        subject_type="market_rate_import",
        subject_id=str(import_id),
        data={"reason": reason.strip()[:500]},
    )


def imports(db: Session) -> list[dict[str, Any]]:
    current = _current(db)
    rows = db.execute(
        text(
            "SELECT i.id, i.source, i.filename, i.first_month, i.last_month, i.commodities,"
            " i.imported_at, i.fetched_from, r.reason, r.removed_at FROM market_rate_imports i"
            " LEFT JOIN market_rate_import_removals r ON r.import_id = i.id"
            " ORDER BY i.imported_at DESC, i.id"
        )
    ).mappings()
    return [
        {
            "id": r["id"],
            "source": r["source"],
            "filename": r["filename"],
            "first_month": r["first_month"],
            "last_month": r["last_month"],
            "materials": r["commodities"],
            "imported_at": r["imported_at"],
            # "monthly download" when the scheduled fetch loaded it, else a person's upload
            "loaded_by": "monthly download" if r["fetched_from"] else "upload",
            "removed": r["removed_at"] is not None,
            "removed_reason": r["reason"],
            "in_use": current is not None and r["id"] == current.id,
        }
        for r in rows
    ]


# -- what the companies read ------------------------------------------------------------------


def _current(db: Session) -> Any:
    """The newest file still in force, or None."""
    return db.execute(
        text(
            "SELECT id, last_month, imported_at FROM market_rate_imports i WHERE source = :s"
            " AND NOT EXISTS (SELECT 1 FROM market_rate_import_removals r"
            " WHERE r.import_id = i.id) ORDER BY imported_at DESC, id LIMIT 1"
        ),
        {"s": WPI},
    ).one_or_none()


def _series(db: Session, import_id: uuid.UUID, code: str | None = None) -> dict[str, list[Any]]:
    rows = db.execute(
        text(
            "SELECT commodity_code, month, value FROM market_rate_points WHERE import_id = :i"
            " AND (CAST(:c AS varchar) IS NULL OR commodity_code = :c) ORDER BY month"
        ),
        {"i": import_id, "c": code},
    ).all()
    out: dict[str, list[Any]] = {}
    for r in rows:
        out.setdefault(r.commodity_code, []).append((r.month, float(r.value)))
    return out


def _pct(now: float, before: float | None) -> float | None:
    return round((now - before) / before * 100, 1) if before else None


def _shift(m: date, by: int) -> date:
    i = m.year * 12 + m.month - 1 + by
    return date(i // 12, i % 12 + 1, 1)


def _source(current: Any) -> dict[str, Any]:
    s = SOURCES[WPI]
    return {
        "key": s.key,
        "name": s.name,
        "publisher": s.publisher,
        "url": s.url,
        "measure": s.measure,
        "frequency": s.frequency,
        "note": s.note,
        "latest_month": current.last_month if current else None,
        "loaded_at": current.imported_at if current else None,
    }


def _provisional(month: date, latest: date) -> bool:
    return month > _shift(latest, -PROVISIONAL_MONTHS)


def _card(c: Commodity, points: list[Any], latest_month: date) -> dict[str, Any]:
    by_month = dict(points)
    month, value = points[-1]
    year = [v for m, v in points if m > _shift(month, -12)]
    return {
        "code": c.code,
        "name": c.name,
        "group": c.group,
        "month": month,
        "value": value,
        "provisional": _provisional(month, latest_month),
        "change_month_pct": _pct(value, by_month.get(_shift(month, -1))),
        "change_12_months_pct": _pct(value, by_month.get(_shift(month, -12))),
        "low_12_months": min(year),
        "high_12_months": max(year),
    }


def overview(db: Session, *, group: str | None = None) -> dict[str, Any]:
    current = _current(db)
    cards: list[dict[str, Any]] = []
    if current is not None:
        series = _series(db, current.id)
        cards = [
            _card(c, series[c.code], current.last_month)
            for c in BASKET
            if c.code in series and (group is None or c.group == group)
        ]
    return {
        "source": _source(current),
        "groups": list(GROUPS),
        "group": group,
        "materials": cards,
    }


def forecast(points: list[Any], months: int = FORECAST_MONTHS) -> list[dict[str, Any]]:
    """A straight line through the last 18 months, held between 85 % and 120 % of the
    latest figure (the price part of Past Data & Forecast's model)."""
    if not points:
        return []
    ys = [v for _, v in points[-TREND_MONTHS:]]
    n = len(ys)
    mx, my = (n - 1) / 2, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in range(n))
    b = sum((x - mx) * (y - my) for x, y in zip(range(n), ys, strict=True)) / sxx if sxx else 0.0
    a = my - b * mx
    last_month, latest = points[-1]
    out = []
    for k in range(1, months + 1):
        value = min(max(a + b * (n - 1 + k), latest * LOW), latest * HIGH)
        out.append({"month": _shift(last_month, k), "value": round(value, 1)})
    return out


def material(db: Session, code: str, *, year: int | None = None) -> dict[str, Any]:
    c = BY_CODE.get(code)
    current = _current(db)
    if c is None or current is None:
        raise NotAvailable()
    points = _series(db, current.id, code).get(code)
    if not points:
        raise NotAvailable()
    latest = current.last_month
    if year is None:
        end = points[-1][0]
        start = _shift(end, -11)
    else:
        start, end = date(year, 1, 1), date(year, 12, 1)
    shown = [(m, v) for m, v in points if start <= m <= end]
    values = [v for _, v in shown]
    ahead = forecast(points)
    last_value = points[-1][1]
    return {
        "source": _source(current),
        "material": {"code": c.code, "name": c.name, "group": c.group},
        "period": {"from": start, "to": end, "year": year},
        "points": [
            {"month": m, "label": _label(m), "value": v, "provisional": _provisional(m, latest)}
            for m, v in shown
        ],
        "summary": {
            "first": values[0] if values else None,
            "last": values[-1] if values else None,
            "change_pct": _pct(values[-1], values[0]) if values else None,
            "low": min(values) if values else None,
            "high": max(values) if values else None,
            "average": round(sum(values) / len(values), 1) if values else None,
        },
        "forecast": {
            "method": "straight line through the last 18 months, held between 85 % and"
            " 120 % of the latest figure; a statistical model, not a language model",
            "points": [{**p, "label": _label(p["month"])} for p in ahead],
            "change_pct": _pct(ahead[-1]["value"], last_value) if ahead else None,
        },
        "years": sorted({m.year for m, _ in points}, reverse=True),
    }
