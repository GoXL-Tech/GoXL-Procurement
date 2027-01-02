"""The starting figures of the cost engine: norms, indicative rates, units and makes.

They come from the approved design (`reference.json`, taken from it word for word). Every one
of them is a starting point a company edits, never a fact about its project: a cost that came
from the indicative rates is always shown as an estimate.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

_RAW: dict[str, Any] = json.loads(
    Path(__file__).with_name("reference.json").read_text(encoding="utf-8")
)

NORMS: list[dict[str, Any]] = _RAW["norms"]
MAKES: list[str] = _RAW["makes"]
UNITS = [(name, re.compile(source, re.I)) for name, source in _RAW["units"].items()]
TERMS = [(name, re.compile(source, re.I)) for name, source in _RAW["terms"]]
RATES = [
    (re.compile(r["match"], re.I), r["unit"], r["material_paise"], r["labour_paise"])
    for r in _RAW["rates"]
]


@lru_cache(maxsize=2048)
def pattern(source: str) -> re.Pattern[str]:
    return re.compile(source, re.I)


def words_pattern(words: str) -> str:
    """The words a person types ("tmt, rebar") as a pattern. Their text is never used as a
    pattern itself, so nobody can write one that hangs the engine."""
    parts = [w.strip() for w in words.split(",") if w.strip()]
    spread = [same for word in parts for same in _everyday(word)]
    return "|".join(f"(^|[^a-z0-9]){re.escape(w)}" for w in spread) or r"(?!)"


# Everyday names also find the way a BOQ words the same material.
_SAME: list[tuple[re.Pattern[str], list[str]]] = [
    (
        re.compile(
            r"^(tmt|tmt steel|tmt bars?|steel bars?|rebar|reinforcement( steel)?|sariya)$", re.I
        ),
        ["tmt", "reinforc", "rebar"],
    ),
    (re.compile(r"^(concrete|rcc|pcc)$", re.I), ["concrete", "rcc", "pcc"]),
    (re.compile(r"^(bricks?|brick ?work|masonry)$", re.I), ["brick", "masonry"]),
    (re.compile(r"^(paint|painting)$", re.I), ["paint", "distemper", "emulsion"]),
    (re.compile(r"^(tiles?|tiling)$", re.I), ["tile", "vitrified", "ceramic"]),
    (
        re.compile(r"^(shuttering|form ?work)$", re.I),
        ["shutter", "form work", "formwork", "centering"],
    ),
    (re.compile(r"^(blocks?|aac)$", re.I), ["block", "aac"]),
]


def _everyday(word: str) -> list[str]:
    for known, others in _SAME:
        if known.match(word):
            return [word, *others]
    return [word]


def unit_of(value: Any) -> str:
    """A unit in one spelling (Cu.M -> cum), or as it was written when it is not known."""
    clean = " ".join(str(value if value is not None else "").split())
    for name, known in UNITS:
        if known.match(clean):
            return str(name)
    return clean


def makes_in(text: str) -> list[str]:
    found = []
    for make in MAKES:
        exact = make in ("ACC", "KEI", "SAIL")  # also ordinary words in small letters
        flags = 0 if exact else re.I
        if re.search(rf"(^|[^a-z]){re.escape(make)}([^a-z]|$)", text, flags):
            found.append(make)
    return found
