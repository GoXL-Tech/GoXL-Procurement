"""The cost engine: what a BOQ line costs, and the most that may be spent on it.

Cost = material + labour + consumables, plus overhead % and establishment %, and the margin on
top. Where the contract gives a rate, the engine works backwards: after margin, overhead and
establishment, what is left is the ceiling for material and labour, split the way the cost is
split. Pure arithmetic on paise with decimals; rounding happens where a figure is stored or
shown.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from decimal import Decimal
from typing import Any

from app.core.money import to_paise
from app.modules.costing.reader import estimate
from app.modules.costing.reference import pattern

ZERO, ONE, HUNDRED = Decimal(0), Decimal(1), Decimal(100)
ESTIMATE = "Indicative estimate"
NO_COST = "No cost yet"
_FAMILY = re.compile("Concrete|Brick|Plaster|Painting|Tiling|Shutter|Structural")
_ORDER = (
    "Shuttering",
    "Plaster",
    "Painting",
    "Tiling and stone",
    "Brick work 230 mm",
    "Weld mesh",
    "TMT / rebar steel",
    "Structural steel",
    "Concrete",
)


def _family(work: str) -> str | None:
    if re.search("TMT|Weld mesh", work):
        return "steel"
    return work if _FAMILY.search(work) else None


def hits(norms: Iterable[dict[str, Any]], line: dict[str, Any]) -> list[dict[str, Any]]:
    """The norms that apply to a line: what one unit of it uses."""
    own = line["name"] or line["description"]
    start = line["description"][:160]
    found: list[dict[str, Any]] = []
    for norm in norms:
        if not norm["on"]:
            continue
        words = pattern(norm["match"])
        if not (words.search(own) or words.search(start)):
            continue
        scale = ONE
        if norm["unit"] not in ("*", line["unit"]):
            if norm["unit"] == "MT" and line["unit"] == "kg":
                scale = Decimal("0.001")
            else:
                continue
        if any(f["item"] == norm["item"] for f in found):
            continue
        found.append({**norm, "per": Decimal(str(norm["per"])) * scale})
    if not found:
        return []
    # One material family a line: concrete that only mentions steel is not counted twice.
    present = list(dict.fromkeys(f["work"] for f in found))
    first = next(
        (w for w in present if w == "Shuttering" and re.search("shutter|form ?work", own, re.I)),
        None,
    )
    if first is None:
        first = (
            "Concrete"
            if line["unit"] == "cum" and "Concrete" in present
            else next((w for w in _ORDER if w in present), None)
        )
    if first is None:
        return found
    return [
        f
        for f in found
        if not _family(f["work"]) or f["work"] == first or _family(f["work"]) == _family(first)
    ]


def cost(
    line: dict[str, Any], settings: dict[str, Any], norms: list[dict[str, Any]]
) -> dict[str, Any]:
    """One unit of a line. `settings` holds overhead, establishment and margin as percents."""
    kind, rate = line["line_type"], Decimal(line["rate_paise"])
    used = [] if kind == "b2b" else hits(norms, line)
    consumables = sum(
        (h["per"] * h["rate_paise"] for h in used if h["kind"] == "consumable" and kind != "sup"),
        ZERO,
    )
    if line.get("consumables_paise") is not None:
        consumables = Decimal(line["consumables_paise"])
    source = ""
    material = labour = ZERO
    known = line.get("material_paise") is not None or line.get("labour_paise") is not None
    if known:
        material = Decimal(line.get("material_paise") or 0)
        labour = Decimal(line.get("labour_paise") or 0)
        source = line.get("cost_source") or "Entered by hand"
    else:
        guess = estimate(f"{line['name']} {line['description'][:120]}", line["unit"])
        if guess:
            material, labour = Decimal(guess[0]), Decimal(guess[1])
            known, source = True, ESTIMATE
    waste = ONE + sum((h["per"] for h in used if h["kind"] == "waste"), ZERO) / HUNDRED
    material *= waste
    if kind == "lab":
        material = ZERO
    if kind == "sup":
        labour = consumables = ZERO
    own_margin = line.get("margin_percent")
    margin = Decimal(str(own_margin if own_margin is not None else settings["margin_percent"]))
    up = ONE + (_pct(settings, "overhead") + _pct(settings, "establishment")) / HUNDRED
    markup = ONE + margin / HUNDRED
    direct = material + labour + consumables
    full = direct * up * markup
    most = rate / (up * markup) if rate > 0 else ZERO
    limit_m = limit_l = limit_b = ZERO
    if rate > 0:
        left = max(ZERO, most - consumables)
        if kind == "b2b":
            limit_b = most
        else:
            if material + labour > 0:
                share = material / (material + labour)
            elif direct > 0:
                share = material / direct
            else:
                share = {"lab": ZERO, "sup": ONE}.get(kind, Decimal("0.65"))
            limit_m = left * share
            limit_l = left - limit_m
    elif known:
        limit_m, limit_l, limit_b = material, labour, material + labour
    got = (rate / (direct * up) - 1) * HUNDRED if rate > 0 and direct > 0 else None
    worth = rate if rate > 0 else full if known else ZERO
    firm = known and source != ESTIMATE
    return {
        "material": material,
        "labour": labour,
        "consumables": consumables,
        "waste": waste,
        "margin_percent": margin,
        "up": up,
        "direct": direct,
        "full": full,
        "most": most,
        "limit_material": limit_m,
        "limit_labour": limit_l,
        "limit_subcontract": limit_b,
        "got_percent": got,
        "rate": worth,
        "source": source or NO_COST,
        "known": known,
        "firm": firm,
        "hits": used,
        "status": _status(known, rate, got, margin, firm),
    }


def _pct(settings: dict[str, Any], name: str) -> Decimal:
    return Decimal(str(settings[f"{name}_percent"]))


def _status(known: bool, rate: Decimal, got: Decimal | None, margin: Decimal, firm: bool) -> str:
    """ok, low (under the target margin), loss, check (an estimate that looks wrong), estimate
    (nobody has confirmed the cost) or need_rate."""
    half = Decimal("0.5")
    if not known and rate <= 0:
        return "need_rate"
    if got is None:
        return "estimate"
    if not firm:
        return "check" if got < margin - half or got > 150 else "estimate"
    if got < 0:
        return "loss"
    return "low" if got < margin - half else "ok"


def counted(lines: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return [x for x in lines if x["included"] and x["quantity"] > 0]


def totals(
    lines: Iterable[dict[str, Any]], settings: dict[str, Any], norms: list[dict[str, Any]]
) -> dict[str, Any]:
    sums = dict.fromkeys(
        ("value", "material", "labour", "consumables", "with_cost", "firm_value", "firm_cost"),
        ZERO,
    )
    counts = {"lines": 0, "loss": 0, "low": 0, "check": 0, "need_rate": 0, "estimate": 0, "ok": 0}
    for line in counted(lines):
        k, quantity = cost(line, settings, norms), line["quantity"]
        counts["lines"] += 1
        counts[k["status"]] += 1
        sums["value"] += k["rate"] * quantity
        if k["direct"] > 0:
            sums["with_cost"] += k["rate"] * quantity
            for part in ("material", "labour", "consumables"):
                sums[part] += k[part] * quantity
            if k["firm"]:
                sums["firm_value"] += k["rate"] * quantity
                sums["firm_cost"] += k["direct"] * k["up"] * quantity
    direct = sums["material"] + sums["labour"] + sums["consumables"]
    overhead = direct * _pct(settings, "overhead") / HUNDRED
    establishment = direct * _pct(settings, "establishment") / HUNDRED
    spend = direct + overhead + establishment
    profit = sums["with_cost"] - spend
    return {
        "value_paise": to_paise(sums["value"]),
        "material_paise": to_paise(sums["material"]),
        "labour_paise": to_paise(sums["labour"]),
        "consumables_paise": to_paise(sums["consumables"]),
        "overhead_paise": to_paise(overhead),
        "establishment_paise": to_paise(establishment),
        "cost_paise": to_paise(spend),
        "profit_paise": to_paise(profit),
        "profit_percent": one_place(profit / spend * HUNDRED) if spend else None,
        "firm_value_paise": to_paise(sums["firm_value"]),
        "firm_cost_paise": to_paise(sums["firm_cost"]),
        "counts": counts,
    }


def one_place(value: Decimal | None) -> str | None:
    return None if value is None else f"{value.quantize(Decimal('0.1')):f}"


# -- what must be bought ---------------------------------------------------------------------

_GRADE = re.compile(r"\bM[ -]?(7\.5|10|15|20|25|30|35|40)\b", re.I)
_LABOUR_OF = {
    "TMT / rebar steel": "Reinforcement cutting, bending and fixing",
    "Weld mesh": "Weld mesh fixing",
    "Brick work 230 mm": "Masonry work",
    "Plaster": "Plaster work",
    "Painting": "Painting work",
    "Tiling and stone": "Tile and stone laying",
    "Shuttering": "Shuttering and centering",
    "Structural steel": "Structural steel fabrication and erection",
}
_WORKED = re.compile("Concrete|TMT|Weld|Brick|Plaster|Painting|Tiling|Shutter|Structural")
_INCLUDED = re.compile(r" \(incl.*\)")
MATERIAL, CONSUMABLE, LABOUR, SUBCONTRACT = "material", "consumable", "labour", "back_to_back"


def _grade(words: str) -> str:
    found = _GRADE.search(words)
    return f" M{found[1]}" if found else ""


def _short(line: dict[str, Any]) -> str:
    name: str = line["name"]
    full = f"{line['parent'][:45].strip()}… {name}" if line["parent"] and len(name) < 70 else name
    return full[:108] + "…" if len(full) > 110 else full


def to_buy(
    lines: Iterable[dict[str, Any]], settings: dict[str, Any], norms: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The BOQ turned into what has to be bought: main materials by their norm, consumables,
    labour and back-to-back work, each with its quantity and the most that may be paid. The
    same material on several lines is one item, its limit averaged by quantity."""
    items: dict[str, dict[str, Any]] = {}

    def add(
        kind: str, name: str, unit: str, line: dict[str, Any], quantity: Decimal, rate: Decimal
    ) -> None:
        key = f"{kind}|{name}|{unit}"[:300]
        item = items.setdefault(
            key,
            {
                "key": key,
                "kind": kind,
                "description": name,
                "unit": unit,
                "trade": line["trade"],
                "quantity": ZERO,
                "value": ZERO,
                "lines": [],
                "makes": [],
            },
        )
        item["quantity"] += quantity
        item["value"] += quantity * rate
        if line["id"] not in item["lines"]:
            item["lines"].append(line["id"])
            item["makes"] += [m for m in line["makes"] if m not in item["makes"]]

    for line in counted(lines):
        k, quantity, unit = cost(line, settings, norms), line["quantity"], line["unit"]
        kind, short, grade = line["line_type"], _short(line), _grade(line["description"])
        if kind == "b2b":
            add(
                SUBCONTRACT,
                f"{short} (back-to-back)",
                unit,
                line,
                quantity,
                k["limit_subcontract"],
            )
            continue
        main = [h for h in k["hits"] if h["kind"] == "main"]
        if kind != "lab" and not line["free_issue"]:
            if main and kind == "sl":
                whole = sum((h["per"] * h["rate_paise"] for h in main), ZERO) or ONE
                for h in main:
                    per = h["per"] * k["waste"]
                    name = (
                        f"Ready-mix concrete{grade}"
                        if re.search("concrete", h["item"], re.I)
                        else _INCLUDED.sub("", h["item"])
                    )
                    limit = k["limit_material"] * (per * h["rate_paise"] / whole) / per
                    add(MATERIAL, name, h["item_unit"], line, quantity * per, limit)
            elif k["limit_material"] > 0 or not k["known"]:
                add(
                    MATERIAL,
                    short,
                    unit,
                    line,
                    quantity * k["waste"],
                    k["limit_material"] / k["waste"],
                )
        if kind != "sup":
            worked = next((h["work"] for h in k["hits"] if _WORKED.search(h["work"])), None)
            name = (
                f"Laying concrete{grade}"
                if worked == "Concrete"
                else _LABOUR_OF.get(worked or "", short)
            )
            add(LABOUR, f"{name} – labour", unit, line, quantity, k["limit_labour"])
            for h in k["hits"]:
                if h["kind"] == "consumable" and h["item_unit"] != "set":
                    add(
                        CONSUMABLE,
                        h["item"],
                        h["item_unit"],
                        line,
                        quantity * h["per"],
                        Decimal(h["rate_paise"]),
                    )
    for item in items.values():
        item["limit_rate_paise"] = (
            to_paise(item["value"] / item["quantity"]) if item["quantity"] else 0
        )
        item["category"] = category_of(item)
    return list(items.values())


def client_supplies(line: dict[str, Any], figures: dict[str, Any]) -> list[dict[str, Any]]:
    """The main materials of a line that the client gives free: nobody buys them, but the work
    uses them. `figures` is the line's own `cost`."""
    if not line["free_issue"]:
        return []
    out = []
    for h in figures["hits"]:
        if h["kind"] == "main":
            name = _INCLUDED.sub("", h["item"])
            out.append(
                {
                    "key": f"free|{name}|{h['item_unit']}"[:300],
                    "description": name,
                    "unit": h["item_unit"],
                    "quantity": line["quantity"] * h["per"],
                }
            )
    return out


_CATEGORIES = [
    ("Tools & Consumables", "binding|electrode"),
    ("Reinforcement Steel", "tmt|reinforc"),
    ("Structural Steel", "structural|ms steel"),
    ("Cement", r"^cement\b"),
    ("Cables & Conductors", "cable|conductor"),
    ("Valves", "valve"),
    ("Pumps", "pump"),
    ("Transformers & Switchgear", r"transformer|panel|distribution board|\bmcc\b"),
    ("Piping & Fittings", "pipe|fitting"),
]
_WORKS = {
    "Civil": "Civil & Structural Works",
    "Electrical": "Electrical Works",
    "Mechanical": "Erection & Fabrication",
    "Plumbing": "Piping & Mechanical Works",
}


def category_of(item: dict[str, Any]) -> str:
    if item["kind"] in (LABOUR, SUBCONTRACT):
        return _WORKS.get(item["trade"], "Civil & Structural Works")
    if item["kind"] == CONSUMABLE:
        return "Tools & Consumables"
    for name, words in _CATEGORIES:
        if re.search(words, item["description"], re.I):
            return name
    return "Civil Materials"
