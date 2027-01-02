"""What a project document says about time: limits such as "within 90 days", and the
completion period. Read with plain rules from text a PDF or Word file carries; a scan or a
drawing is kept and says that nobody has read it.
"""

from __future__ import annotations

import re
from typing import Any

from app.integrations.parsing.text import InvalidDocument, read_text

KINDS = ("boq", "tender", "contract", "drawing", "specification", "client_schedule", "other")
_GUESS = (
    (r"boq|bill of|schedule of quant", "boq"),
    (r"drawing|dwg|layout|plan|elevation|section|ga[-_ ]|\.(png|jpe?g)$", "drawing"),
    (r"spec", "specification"),
    (r"contract|agreement|loi|work ?order|\bgcc\b|\bscc\b", "contract"),
    (r"tender|nit|rfp", "tender"),
    (r"schedule|programme|milestone", "client_schedule"),
)
_WITHIN = re.compile(
    r"([^.;:]{0,70}?)\bwithin\s+(\d{1,3})\s*(?:\([a-z ]+\)\s*)?(months?|weeks?|days?)\b", re.I
)
_PERIOD = re.compile(
    r"(?:completion|duration|time)\s*(?:period|limit|allowed)?[^.]{0,40}?(\d{1,3})\s*"
    r"(?:\([a-z ]+\)\s*)?months",
    re.I,
)
_REVISION = re.compile(r"([ _-]?(rev|ro|r)[ _-]?\d+)?\.\w+$", re.I)
MOST = 6


def kind_of(filename: str) -> str:
    return next((k for words, k in _GUESS if re.search(words, filename, re.I)), "other")


def base_name(filename: str) -> str:
    """The name without its revision, so that R1 of a drawing is known to follow R0."""
    return _REVISION.sub("", filename).strip().lower() or filename.lower()


def limits_in(words: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for found in _WITHIN.finditer(words):
        count, unit = int(found[2]), found[3].lower()
        days = round(count * 30.4) if unit[0] == "m" else count * 7 if unit[0] == "w" else count
        label = f"{found[1].strip()[-55:].strip() or 'Milestone'} within {count} {unit}"
        if days > 13 and all(x["label"] != label for x in out):
            out.append({"label": label, "days": days, "added": False})
        if len(out) == MOST:
            break
    return out


def period_in(words: str) -> int | None:
    found = _PERIOD.search(words)
    return int(found[1]) if found and 1 <= int(found[1]) <= 120 else None


def read(data: bytes, filename: str) -> dict[str, Any]:
    nothing: dict[str, Any] = {"limits": [], "months": None}
    lowered = filename.lower()
    if lowered.endswith((".xlsx", ".csv")):
        return {**nothing, "note": "Kept. To bring in its quantities, use Add your BOQ."}
    if lowered.endswith(".txt"):
        words = data.decode("utf-8-sig", errors="replace")
    elif lowered.endswith((".pdf", ".docx")):
        try:
            words = " ".join(f.text for f in read_text(data, filename).fragments)
        except InvalidDocument:
            return {**nothing, "note": "Kept. The text of this file could not be read."}
    else:
        return {**nothing, "note": "Kept. A picture has no text to read."}
    words = re.sub(r"\s+", " ", words)
    if len(words.strip()) < 40:
        return {**nothing, "note": "Kept. This is a scan with no readable text."}
    limits, months = limits_in(words), period_in(words)
    count = len(limits)
    note = f"Read. {count or 'No'} time limit{'' if count == 1 else 's'} found"
    note += f", completion in {months} months." if months else "."
    return {"limits": limits, "months": months, "note": note}
