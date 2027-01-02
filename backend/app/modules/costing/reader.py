"""Reading a BOQ, tender or work order as people really send it.

Any sheet with a description, a unit and a quantity is read, whatever the columns are called
and wherever the heading row is. Section headings, sub-items "a) b)", rate-only lines, "OR"
alternatives and a separate rate-working sheet are understood. Nothing is corrected silently:
whatever does not add up is a flag on the line or a check on the document, and a person
decides. This is the approved design's reader, moved to the server.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable
from decimal import Decimal, InvalidOperation
from typing import Any

from app.core.money import to_paise
from app.modules.costing.reference import MAKES, RATES, TERMS, makes_in, unit_of

__all__ = ["MAKES", "line_type", "read_sheets", "read_text_lines", "trade_of"]

Rows = list[list[str]]
ZERO = Decimal(0)
MAX_LINES = 5000


def text_of(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value if value is not None else "")).strip()


_NUMBER = re.compile(r"^-?\d+(\.\d+)?([eE][+-]?\d+)?$")


def number(value: Any) -> Decimal | None:
    clean = re.sub(r"[,₹\s]", "", str(value if value is not None else ""))
    if not _NUMBER.match(clean):
        return None
    try:
        found = Decimal(clean)
    except InvalidOperation:
        return None
    return found if abs(found) < Decimal(10) ** 15 else None


def positive(value: Decimal | None) -> Decimal:
    return value if value is not None and value > 0 else ZERO


def rupees(amount: Decimal) -> str:
    """A whole-rupee figure for a sentence, in the Indian grouping."""
    whole = str(math.floor(amount + Decimal("0.5")))
    head, tail = whole[:-3], whole[-3:]
    parts: list[str] = []
    while head:
        parts.insert(0, head[-2:])
        head = head[:-2]
    return "₹" + ",".join([*parts, tail])


# -- what kind of line it is ---------------------------------------------------------------

_LABOUR = re.compile(
    r"free ?issue|\bfim\b.*all|labou?r only|excavat|dismant|dismtl|dismn?tl|dsmn|demoli|carting"
    r"|disposal|shifting|cutting of|rolling|compaction of subgrade|preparation of"
    r"|surface dressing|removal of",
    re.I,
)
_SUPPLIED = re.compile(r"supply|supplying|providing and (laying|fixing)", re.I)
_SUBCONTRACT = re.compile(
    r"alumin[^.]*(window|door|glaz|partition|work|composite)|structural glazing|\bacp\b"
    r"|anti[- ]?termite|water ?proofing|false ceiling|pre[- ]?engineered|\bpeb\b|road marking"
    r"|fire ?alarm system",
    re.I,
)
_SUPPLY = re.compile(
    r"^\s*supply(ing)?( of| only)?\b(?!.*(laying|fixing|erection|install|apply))", re.I
)
_FREE = re.compile(r"\bfim\b|free ?issue", re.I)
TYPES = {
    "sl": "Supply and lay",
    "lab": "Labour only (material free issue)",
    "sup": "Supply only",
    "b2b": "Back-to-back subcontract",
}


def line_type(description: str) -> str:
    if _LABOUR.search(description) and not _SUPPLIED.search(description):
        return "lab"
    if _SUBCONTRACT.search(description):
        return "b2b"
    return "sup" if _SUPPLY.search(description) else "sl"


_ELECTRICAL = re.compile(
    r"cable|earthing|\bpanel\b|transformer|lighting|luminaire|switch|wiring|conduit|\bdb\b|busbar",
    re.I,
)
_PIPED = re.compile(
    r"pipe|valve|pump|hydrant|sanitary|plumbing|water closet|wash basin|cistern|urinal|faucet"
    r"|nahani|drainage pipe",
    re.I,
)
_PLUMBING = re.compile(
    r"sanitary|closet|basin|cistern|urinal|faucet|nahani|upvc|cpvc",
    re.I,
)
_MECHANICAL = re.compile(
    r"equipment erection|conveyor|crane|duct|hvac|compressor|vessel|tank erection", re.I
)


def trade_of(words: str) -> str:
    if _ELECTRICAL.search(words):
        return "Electrical"
    if _PIPED.search(words):
        return "Plumbing" if _PLUMBING.search(words) else "Mechanical"
    return "Mechanical" if _MECHANICAL.search(words) else "Civil"


def estimate(description: str, unit: str) -> tuple[int, int] | None:
    """An indicative material and labour rate, for a line whose cost nobody has given."""
    for words, its_unit, material, labour in RATES:
        if its_unit == unit and words.search(description):
            return material, labour
    return None


# -- one sheet -----------------------------------------------------------------------------

_HEAD = {
    "no": re.compile(r"^(s\.? ?n(o)?\.?|sr\.? ?no\.?|item ?no\.?|no\.?|#|item code)$", re.I),
    "desc": re.compile(r"desc|particular|item of work|name of (item|work)", re.I),
    "unit": re.compile(r"^(unit|uom|units)\b", re.I),
    "qty": re.compile(r"qty|quantity|quantit", re.I),
    "rate": re.compile(r"\brate", re.I),
    "amt": re.compile(r"amount|total amount|value", re.I),
    "rem": re.compile(r"remark|consider|consdier|working|note", re.I),
    "lab": re.compile(r"^labou?r", re.I),
    "mat": re.compile(r"^material", re.I),
    "boqrate": re.compile(r"boq rate", re.I),
}
_RATE_WORD = re.compile("rate", re.I)
_ROMAN = re.compile(r"^\(?(i{1,3}|iv|v|vi{1,3}|ix|x|xi{1,2})\)", re.I)
_LETTER = re.compile(r"^\(?([a-h])\s*\)", re.I)
_SECTION_NO = re.compile(r"^\s*[A-Z]\.\s*")


class Heading:
    """Which column holds what, and the row the headings are on."""

    def __init__(self) -> None:
        self.at: dict[str, int] = {}
        self.rates: list[int] = []
        self.row = 0

    def cell(self, row: list[str], name: str) -> str:
        index = self.at.get(name)
        return row[index] if index is not None and index < len(row) else ""


def find_heading(rows: Rows) -> Heading | None:
    for i, row in enumerate(rows[:25]):
        found = Heading()
        at = found.at
        for j, cell in enumerate(row):
            words = text_of(cell)
            if not words:
                continue
            if _HEAD["desc"].search(words) and "desc" not in at:
                at["desc"] = j
            elif _HEAD["lab"].search(words):
                at.setdefault("lab", j)
            elif _HEAD["mat"].search(words):
                at.setdefault("mat", j)
            elif _HEAD["boqrate"].search(words):
                at["boqrate"] = j
            elif _HEAD["unit"].search(words) and not _RATE_WORD.search(words):
                at["unit"] = j
            elif _HEAD["amt"].search(words) and not _RATE_WORD.search(words):
                at.setdefault("amt", j)
            elif _HEAD["rate"].search(words):
                found.rates.append(j)
            elif _HEAD["qty"].search(words):
                at["qty"] = j
            elif _HEAD["no"].search(words):
                at["no"] = j
            elif _HEAD["rem"].search(words):
                at["rem"] = j
        if "desc" in at and "unit" in at and ("qty" in at or ("lab" in at and "mat" in at)):
            found.row = i
            if "no" not in at and at["desc"] != 0:
                at["no"] = 0
            return found
    return None


_TOTAL = re.compile(r"total basic|sub ?total|grand total|total cost|^total\b|gst", re.I)
_RATE_ONLY = re.compile(r"^(ro|r\.o\.|rate only)$", re.I)
NO_RATE, NO_QUANTITY = "No rate in file", "No quantity"
RATE_ONLY = "Rate only – no quantity"
AMOUNT_DIFFERS = "Quantity × rate differs from amount"


class Document:
    """What has been read so far."""

    def __init__(self) -> None:
        self.lines: list[dict[str, Any]] = []
        self.checks: list[dict[str, str]] = []
        self.terms: list[dict[str, str]] = []
        self.sheets: list[dict[str, str]] = []
        self.stated = ZERO
        self.kind = ""

    def add(self, **line: Any) -> dict[str, Any]:
        if len(self.lines) >= MAX_LINES:
            raise ValueError(f"a BOQ of more than {MAX_LINES} lines cannot be read at once")
        line = {
            "section": "",
            "parent": "",
            "remark": "",
            "free_issue": False,
            "rate_only": False,
            "alternative": False,
            "included": True,
            "rate_alt_paise": None,
            "material_paise": None,
            "labour_paise": None,
            "cost_source": "",
            **line,
        }
        self.lines.append(line)
        return line


def _differs(quantity: Decimal, rate: Decimal, amount: Decimal, share: str) -> bool:
    if not (quantity > 0 and rate > 0 and amount > 0):
        return False
    return abs(quantity * rate - amount) > max(Decimal(2), amount * Decimal(share))


def _paise(amount: Decimal) -> int:
    return to_paise(amount * 100)


class _Sheet:
    def __init__(self, name: str, heading: Heading, out: Document) -> None:
        self.name, self.heading, self.out = name, heading, out
        self.section = self.sub = ""
        self.code = self.item = ""
        self.used = self.either = False
        self.stated: dict[str, Decimal] = {}
        self.summed: dict[str, Decimal] = {}

    def read(self, rows: Rows) -> None:
        for i in range(self.heading.row + 1, len(rows)):
            self._row(i, rows[i])
        for section, stated in self.stated.items():
            summed = self.summed.get(section, ZERO)
            if abs(summed - stated) > 100:
                self.out.checks.append(
                    {
                        "kind": "total",
                        "text": f"Section “{section}”: priced lines add to {rupees(summed)} but"
                        f" the file’s section total says {rupees(stated)} (difference"
                        f" {rupees(abs(summed - stated))}).",
                    }
                )

    def _row(self, i: int, row: list[str]) -> None:
        h = self.heading
        no = text_of(h.cell(row, "no"))
        description = text_of(h.cell(row, "desc"))
        unit_text = text_of(h.cell(row, "unit"))
        raw_quantity = text_of(h.cell(row, "qty"))
        quantity = number(h.cell(row, "qty"))
        rates = [number(row[j]) if j < len(row) else None for j in h.rates]
        amount = number(h.cell(row, "amt"))
        everything = " ".join(t for t in map(text_of, row) if t)
        if not everything:
            return
        if _TOTAL.search(everything) and not unit_text:
            figures = [n for n in map(number, row) if n is not None and n > 1]
            if re.search("basic", everything, re.I) and figures:
                self.out.stated += figures[-1]
            return
        rate_only = bool(_RATE_ONLY.match(raw_quantity))
        has_quantity = positive(quantity) > 0 or rate_only
        if not unit_text or (not has_quantity and not any(positive(r) > 0 for r in rates)):
            self._heading_row(no, description, amount)
            return
        self._line(i, row, no, description, unit_text, quantity, rates, amount, rate_only=rate_only)

    def _heading_row(self, no: str, description: str, amount: Decimal | None) -> None:
        """A row that is not a line: a section, an item that its sub-items follow, or "OR"."""
        if re.match(r"^or$", description, re.I):
            self.either = True
            return
        a_section = (
            no.isdigit()
            and description
            and len(description) < 90
            and (positive(amount) > 0 or description == description.upper())
        ) or (not description and re.match(r"^\s*[A-Z]\.\s", no))
        if a_section:
            self.section = _SECTION_NO.sub("", description or no)
            if amount is not None and amount > 0:
                self.stated[self.section] = amount
            self.code = self.item = self.sub = ""
            self.used = False
            return
        if not description:
            return
        if _LETTER.match(description) or _ROMAN.match(description):
            self.sub = description
        elif no:
            self.code, self.item, self.sub, self.used = no, description, "", False
        elif len(description) > 25:
            if not self.item or self.used:
                self.item, self.used = description, False
            else:
                self.item += " " + description

    def _line(
        self,
        i: int,
        row: list[str],
        no: str,
        description: str,
        unit_text: str,
        quantity: Decimal | None,
        rates: list[Decimal | None],
        amount: Decimal | None,
        *,
        rate_only: bool,
    ) -> None:
        out, h = self.out, self.heading
        code, name, parent = no, description, ""
        letter, roman = _LETTER.match(description), _ROMAN.match(description)
        if letter or roman or (not no and self.item and len(description) < 60):
            parent = self.item
            mark = (letter or roman).group(0) if (letter or roman) else ""  # type: ignore[union-attr]
            code = f"{self.code} " if self.code else ""
            code += re.sub(r"[()\s]", "", mark)
            group = _LETTER.sub("", self.sub).strip() + " – " if self.sub and roman else ""
            name = group + _ROMAN.sub("", _LETTER.sub("", description)).strip()
        elif no:
            self.code, self.item, self.sub = no, "", ""
        self.used = True
        if "boqrate" in h.at:
            rate = positive(number(h.cell(row, "boqrate")))
        else:
            rate = positive(rates[0]) if rates else ZERO
        count = positive(quantity)
        paid = positive(amount)
        unit = "" if rate_only and re.match(r"^ro$", unit_text, re.I) else unit_of(unit_text)
        flags = []
        if rate <= 0:
            flags.append(NO_RATE)
        if rate_only:
            flags.append(RATE_ONLY)
        elif count <= 0:
            flags.append(NO_QUANTITY)
        if _differs(count, rate, paid, "0.001"):
            flags.append(AMOUNT_DIFFERS)
        if paid > 0 and self.section:
            self.summed[self.section] = self.summed.get(self.section, ZERO) + paid
        long = f"{parent} — {name}" if parent else name
        out.add(
            sheet=self.name,
            row=i + 1,
            code=code.strip() or str(len(out.lines) + 1),
            section=self.section,
            parent=parent,
            name=name,
            description=long,
            unit=unit or unit_of(unit_text) or "Nos",
            quantity=count,
            rate_paise=_paise(rate),
            amount_paise=_paise(paid if paid > 0 else count * rate),
            line_type=line_type(long),
            trade=trade_of(f"{long} {self.section}"),
            free_issue=bool(_FREE.search(long)),
            rate_only=rate_only,
            alternative=self.either or bool(re.search(r"\bOR\b", name)),
            remark=text_of(h.cell(row, "rem")),
            flags=flags,
            included=not rate_only,
        )
        self.either = False


def _rate_sheet(
    rows: Rows, h: Heading, into: dict[str, tuple[Decimal, Decimal, Decimal | None]]
) -> None:
    for row in rows[h.row + 1 :]:
        code = text_of(h.cell(row, "no") if "no" in h.at else (row[0] if row else ""))
        labour, material = (
            positive(number(h.cell(row, "lab"))),
            positive(number(h.cell(row, "mat"))),
        )
        if code and (labour > 0 or material > 0):
            boq = number(h.cell(row, "boqrate")) if "boqrate" in h.at else None
            into[code] = (material, labour, boq)


# -- contract terms ------------------------------------------------------------------------


def _scan_terms(strings: Iterable[str], terms: list[dict[str, str]]) -> None:
    for s in strings:
        if not 8 <= len(s) <= 400:
            continue
        for name, words in TERMS:
            if words.search(s):
                known = any(t["text"] == s for t in terms)
                if not known and sum(t["term"] == name for t in terms) < 2:
                    terms.append({"term": name, "text": s})
                break


# -- the whole document --------------------------------------------------------------------


def _finish(
    out: Document, rates: dict[str, tuple[Decimal, Decimal, Decimal | None]]
) -> dict[str, Any]:
    mismatched = below = 0
    short = ZERO
    for line in out.lines:
        line["makes"] = makes_in(f"{line['description']} {line['remark']}")
        known = rates.get(line["code"]) or rates.get(line["code"].strip())
        rate = line["rate_paise"]
        if known:
            material, labour, boq = known
            line["material_paise"], line["labour_paise"] = _paise(material), _paise(labour)
            line["cost_source"] = "File rate working"
            if boq is not None and boq > 0 and rate > 0 and abs(_paise(boq) - rate) > 50:
                mismatched += 1
                line["rate_alt_paise"] = _paise(boq)
                line["flags"].append(f"Rate working sheet shows BOQ rate ₹{boq.normalize():f}")
            cost = _paise(material) + _paise(labour)
            if 0 < rate < cost:
                below += 1
                short += (cost - rate) * line["quantity"]
                line["flags"].append("BOQ rate is below material + labour")
        elif rate > 0:
            guess = estimate(line["description"], line["unit"])
            if guess and sum(guess) > rate * 3:
                line["flags"].append("Check unit and rate")
        line["check"] = bool(line["flags"] or not line["unit"] or len(line["description"]) < 12)
    if mismatched:
        out.checks.append(
            {
                "kind": "rate",
                "text": f"{mismatched} lines have a BOQ rate that does not match the rate shown"
                " in the file’s own rate working sheet.",
            }
        )
    if below:
        out.checks.append(
            {
                "kind": "loss",
                "text": f"{below} lines on the BOQ tab are priced below the material + labour"
                f" cost in your rate sheet (about {rupees(short / 100)} short before overheads)."
                " Confirm which rate was actually submitted.",
            }
        )
    total = Decimal(sum(x["amount_paise"] for x in out.lines)) / 100
    if out.stated and abs(total - out.stated) > 100:
        out.checks.insert(
            0,
            {
                "kind": "total",
                "text": f"The file states a total of {rupees(out.stated)} but its priced lines"
                f" add to {rupees(total)}. Check the total formulas before quoting.",
            },
        )
    either = sum(x["alternative"] for x in out.lines)
    if either:
        out.checks.append(
            {
                "kind": "alternative",
                "text": f"{either} lines are “OR” alternatives. Untick the option you will not"
                " execute so it is not counted twice.",
            }
        )
    priced, count = sum(x["rate_paise"] > 0 for x in out.lines), len(out.lines)
    if not out.kind:
        out.kind = (
            "Blank BOQ (to be quoted)"
            if not priced
            else "Partly priced BOQ"
            if priced < count * 0.6
            else "Priced BOQ"
        )
    if len(out.terms) > 3 and not re.search("work order", out.kind, re.I):
        out.kind = "Tender with BOQ – " + out.kind.lower()
    return {
        "document_type": out.kind,
        "lines": out.lines,
        "checks": out.checks,
        "terms": out.terms,
        "sheets": out.sheets,
    }


def read_sheets(sheets: list[tuple[str, Rows]]) -> dict[str, Any]:
    out = Document()
    rates: dict[str, tuple[Decimal, Decimal, Decimal | None]] = {}
    loose: list[str] = []
    for name, rows in sheets:
        heading = find_heading(rows)
        if heading and "lab" in heading.at and "mat" in heading.at:
            _rate_sheet(rows, heading, rates)
            out.sheets.append({"name": name, "as": "Rate working"})
        elif heading and "qty" in heading.at:
            before = len(out.lines)
            _Sheet(name, heading, out).read(rows)
            _scan_terms((text_of(c) for row in rows for c in row if number(c) is None), out.terms)
            out.sheets.append({"name": name, "as": f"{len(out.lines) - before} BOQ lines"})
        else:
            loose += [s for row in rows if (s := ": ".join(t for t in map(text_of, row) if t))]
            out.sheets.append({"name": name, "as": "Terms / cover"})
    _scan_terms(loose, out.terms)
    return _finish(out, rates)


# -- text: the layer of a PDF, or what somebody pasted ---------------------------------------

_U = "(M2|M3|MT|M|EA|NOS|Nos|KG|Kg|LS|AU|SET|Set|Sqm|SQM|Cum|CUM|Rmt|RMT|Mtr|MTR|Each|No|Ltr|Bag)"
_N = r"([\d,]+(?:\.\d+)?)"
_ORDER = re.compile(rf"^(\d+)\s+(\d{{5,}})\s+(.+?)\s*{_N}\s*{_U}\b")
_UNIT_FIRST = re.compile(
    rf"^(\d+(?:\.\d+)*|[a-z]\))[\s.)]+(.+?)\s+{_U}\.?\s+{_N}(?:\s+{_N})?(?:\s+{_N})?\s*$", re.I
)
_QUANTITY_FIRST = re.compile(
    rf"^(\d+(?:\.\d+)*)[\s.)]+(.+?)\s+{_N}\s+{_U}\.?(?:\s+{_N})?(?:\s+{_N})?\s*$", re.I
)
MAX_TEXT_LINE = 1000  # a longer line is prose, and not worth the matching


def read_text_lines(raw: list[str]) -> dict[str, Any]:
    out = Document()
    strings = [s[:MAX_TEXT_LINE] for s in map(text_of, raw)]
    an_order = any(_ORDER.match(s) for s in strings)
    section = ""
    last: dict[str, Any] | None = None

    def add(
        code: str,
        description: str,
        unit: str,
        *figures: str | None,
        row: int,
    ) -> dict[str, Any]:
        quantity, rate, amount = (positive(number(f)) for f in figures)
        flags = [] if rate > 0 else [NO_RATE]
        if _differs(quantity, rate, amount, "0.002"):
            flags.append(AMOUNT_DIFFERS)
        return out.add(
            sheet="Document",
            row=row,
            code=code,
            section=section,
            name=description,
            description=description,
            unit=unit_of(unit),
            quantity=quantity,
            rate_paise=_paise(rate),
            amount_paise=_paise(amount if amount > 0 else quantity * rate),
            line_type=line_type(description),
            trade=trade_of(description),
            flags=flags,
        )

    for i, s in enumerate(strings, start=1):
        if m := _ORDER.match(s):
            last = add(m[1], m[3], m[5], m[4], None, None, row=i)
            continue
        if last is not None and re.match(r"^net value of item", s, re.I):
            figures = re.findall(r"[\d,]+\.\d+", s)
            if len(figures) > 1:
                rate, amount = positive(number(figures[0])), positive(number(figures[1]))
                last["rate_paise"], last["amount_paise"] = _paise(rate), _paise(amount)
                last["flags"] = [f for f in last["flags"] if f != NO_RATE]
                if _differs(last["quantity"], rate, amount, "0.002"):
                    last["flags"].append(AMOUNT_DIFFERS)
            last = None
            continue
        if an_order:
            continue
        if m := _UNIT_FIRST.match(s):
            add(m[1], m[2], m[3], m[4], m[5], m[6], row=i)
        elif m := _QUANTITY_FIRST.match(s):
            add(m[1], m[2], m[4], m[3], m[5], m[6], row=i)
        elif re.match(r"^\d+\s+[A-Z][^:]{8,90}$", s) and not re.search(r"\d{4,}", s):
            section = re.sub(r"^\d+\s+", "", s)
    _scan_terms(strings, out.terms)
    if any(re.search("work order", s, re.I) for s in strings):
        out.kind = "Work order"
    if any(re.search("cement and steel fim", s, re.I) for s in strings):
        out.checks.append(
            {
                "kind": "free_issue",
                "text": "Cement and steel are free-issue (supplied by the client). Do not raise"
                " purchase orders for them; track what is received and used.",
            }
        )
    out.sheets.append({"name": "Document text", "as": f"{len(out.lines)} lines"})
    return _finish(out, {})


Reader = Callable[[bytes, str], dict[str, Any]]
