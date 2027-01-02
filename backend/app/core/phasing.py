"""The approved design's planning assumptions for a line of a bill of quantities: what kind
of material it is or whether it is work, which department usually buys it, when in a project
it is usually needed and how long it takes to arrive.

They are a first guess that a person changes on the screen, never a fact about a project.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass

__all__ = ["BY_MODEL", "Guess", "guess", "needed_by", "shares"]


@dataclass(frozen=True)
class Guess:
    category: str
    service: bool
    department: str
    starts: int  # percent of the project's time when it is first needed
    lead_days: int


_WORK = re.compile(
    r"\b(erection|installation|installing|fabrication|laying|testing|commissioning|hire|rental"
    r"|manpower|labou?r|works?|painting|scaffolding|excavation|services?|maintenance|amc"
    r"|transportation|dismantling|supervision|survey|consultancy|termination|grouting"
    r"|hydrotest\w*)\b",
    re.I,
)
# The first that matches wins: (words, category, department, starts, lead days).
_KINDS: tuple[tuple[re.Pattern[str], str, str, int, int], ...] = tuple(
    (re.compile(words, re.I), name, department, starts, lead)
    for words, name, department, starts, lead in (
        (r"cement", "Cement", "Civil", 3, 7),
        (r"tmt|rebar|reinforc", "Reinforcement Steel", "Civil", 3, 15),
        (r"steel|plate|girder|section|angle|channel", "Structural Steel", "Civil", 5, 25),
        (r"cable|conductor|wire", "Cables & Conductors", "Electrical", 45, 35),
        (r"copper|alumin|busbar", "Aluminium & Copper", "Electrical", 40, 20),
        (r"pipe|fitting|flange|elbow", "Piping & Fittings", "Piping", 25, 40),
        (r"valve", "Valves", "Piping", 30, 60),
        (r"pump", "Pumps", "Mechanical", 20, 80),
        (
            r"transformer|switchgear|panel|\bmcc\b|breaker",
            "Transformers & Switchgear",
            "Electrical",
            30,
            110,
        ),
        (r"motor|\bdrives?\b|vfd|servo", "Motors & Drives", "Electrical", 25, 55),
        (r"bearing|gear ?box|coupling", "Bearings & Power Transmission", "Mechanical", 30, 20),
        (r"hydraulic|pneumatic|cylinder", "Hydraulics & Pneumatics", "Mechanical", 15, 60),
        (r"\bplc\b|scada|automation|instrument", "Automation & Controls", "EC / IT", 35, 70),
        (r"diesel|\bhsd\b|fuel|lubric|\boil\b", "Fuel & Lubricants", "Maintenance", 5, 5),
        (r"sand|aggregate|brick|block|concrete|tile|paint", "Civil materials", "Civil", 5, 10),
    )
)
_OTHER = ("Tools & Consumables", "Maintenance", 10, 10)

# How a budget is usually split, by kind of business, before its BOQ says better.
_NAMES = ("Civil", "Mechanical", "Piping", "Electrical", "EC / IT", "Maintenance", "Admin")
BY_MODEL = {
    model: dict(zip(_NAMES, parts, strict=True))
    for model, parts in {
        "epc": (28, 18, 18, 16, 8, 6, 6),
        "civil_infrastructure": (55, 12, 10, 10, 4, 5, 4),
        "manufacturing_capex": (14, 34, 8, 22, 10, 8, 4),
        "other": (20, 20, 10, 25, 10, 10, 5),
    }.items()
}


def guess(description: str, category: str | None = None, *, service: bool | None = None) -> Guess:
    """`category` is what the BOQ itself says, when it does; the description is asked next."""
    work = bool(_WORK.search(description)) if service is None else service
    for text in (category or "", description):
        for words, name, department, starts, lead in _KINDS:
            if text and (text == name or words.search(text)):
                return Guess("Services" if work else name, work, department, starts, lead)
    name, department, starts, lead = _OTHER
    return Guess("Services" if work else name, work, department, starts, lead)


def needed_by(starts: int, start: dt.date, months: int) -> dt.date:
    return start + dt.timedelta(days=int(months * 30.4 * starts / 100))


def shares(value_by_name: dict[str, int]) -> dict[str, int]:
    """Each one's part of the whole in basis points, adding up to exactly 10,000."""
    total = sum(value_by_name.values())
    if total <= 0:
        return {}
    out = {k: v * 10_000 // total for k, v in value_by_name.items() if v > 0}
    out[max(out, key=lambda k: out[k])] += 10_000 - sum(out.values())
    return out
