"""The planning assumptions: the order of work on a site, when each stage usually runs, the
gang that does it and what the gang finishes in a day. From the approved design. They are a
starting point that engineers change on the schedule, and the screen says so.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = ["BUY_DAYS", "GANG_DAY_PAISE", "STAGES", "Stage", "category_of", "lead_of", "stage_of"]

BUY_DAYS = 21  # quotations, comparison and approval before an order goes out
GANG_DAY_PAISE = 850_00  # one person for a day, to turn a labour value into days


@dataclass(frozen=True)
class Stage:
    key: str
    name: str
    begins: int  # percent of the project's time
    ends: int
    after: str
    words: re.Pattern[str]
    gang: dict[str, int]
    output: dict[str, float]  # what one gang finishes in a day, by unit


def _stage(
    key: str,
    name: str,
    begins: int,
    ends: int,
    after: str,
    words: str,
    gang: dict[str, int],
    output: dict[str, float],
) -> Stage:
    return Stage(key, name, begins, ends, after, re.compile(words, re.I), gang, output)


STAGES: dict[str, Stage] = {
    s.key: s
    for s in (
        _stage(
            "prelim",
            "Mobilisation and site setup",
            0,
            6,
            "",
            r"mobili|site office|temporary|survey|barricad|preliminar",
            {"Supervisor": 1, "Helper": 4},
            {},
        ),
        _stage(
            "demol",
            "Demolition and dismantling",
            3,
            12,
            "prelim",
            r"demoli|dismantl|chipping|breaking (of|existing)",
            {"Skilled worker": 2, "Helper": 8},
            {"cum": 6, "sqm": 30, "MT": 2},
        ),
        _stage(
            "earth",
            "Earthwork and excavation",
            4,
            22,
            "prelim",
            r"excavat|earth ?work|back ?fill|filling|compaction|grading|site clearance"
            r"|embankment|sub ?grade|soling|murrum|\bexca",
            {"Machine operator": 2, "Helper": 6},
            {"cum": 120, "sqm": 600, "MT": 150},
        ),
        _stage(
            "found",
            "Piling and foundations",
            10,
            32,
            "earth",
            r"pil(e|ing)\b|foundation|footing|raft|\bpcc\b|anti.?termite",
            {"Mason": 3, "Carpenter": 3, "Bar bender": 3, "Helper": 10},
            {"cum": 12, "sqm": 60, "MT": 1.2, "Rmt": 20, "m": 20},
        ),
        _stage(
            "rcc",
            "Concrete and reinforcement",
            16,
            56,
            "found",
            r"concrete|\brcc\b|reinforc|\btmt\b|shutter|formwork|\bM[ -]?[1-4][05]\b",
            {"Mason": 2, "Carpenter": 4, "Bar bender": 4, "Helper": 10},
            {"cum": 15, "sqm": 25, "MT": 1, "kg": 1000, "Rmt": 25},
        ),
        _stage(
            "steel",
            "Structural steel fabrication and erection",
            28,
            62,
            "rcc",
            r"structural steel|ms (structur|section)|truss|purlin|gantry|pipe ?rack"
            r"|steel (work|structure|fabricat)",
            {"Fabricator": 3, "Welder": 4, "Rigger": 2, "Helper": 6},
            {"MT": 1.2, "kg": 1200, "sqm": 40},
        ),
        _stage(
            "water",
            "Waterproofing",
            36,
            70,
            "rcc",
            r"water ?proof|damp proof|membrane",
            {"Applicator": 4, "Helper": 4},
            {"sqm": 100, "Rmt": 60},
        ),
        _stage(
            "mason",
            "Masonry and plaster",
            40,
            72,
            "rcc",
            r"brick|block ?work|masonry|plaster|plstr|punning",
            {"Mason": 6, "Helper": 8},
            {"cum": 6, "sqm": 60},
        ),
        _stage(
            "pipe",
            "Piping, plumbing and drainage",
            42,
            82,
            "rcc",
            r"pip(e|ing)|plumb|sanitary|drain|sewer|valve|pump|water supply|manhole|fitting",
            {"Pipe fitter": 3, "Welder": 2, "Helper": 5},
            {"Rmt": 30, "m": 30, "Nos": 6, "MT": 0.8},
        ),
        _stage(
            "equip",
            "Equipment erection",
            46,
            80,
            "found",
            r"transformer|motor|compressor|crane|equipment|machin|boiler|tank|vessel|\bsrv\b"
            r"|bearing|hydraulic|conveyor",
            {"Rigger": 4, "Fitter": 3, "Helper": 6},
            {"Nos": 1, "Set": 1},
        ),
        _stage(
            "elec",
            "Electrical works",
            46,
            86,
            "rcc",
            r"cable|electri|earthing|lighting|panel|switch ?gear|conduit|wiring|transmission"
            r"|\bmcc\b|busbar|conductor",
            {"Electrician": 4, "Cable jointer": 1, "Helper": 5},
            {"m": 200, "Rmt": 200, "Nos": 8, "kg": 250},
        ),
        _stage(
            "hvac",
            "HVAC and fire fighting",
            52,
            86,
            "mason",
            r"hvac|duct|air ?condition|fire (fight|alarm|hydrant|protection)|sprinkler|ventilat",
            {"Technician": 4, "Helper": 4},
            {"Rmt": 25, "sqm": 30, "Nos": 6},
        ),
        _stage(
            "inst",
            "Instrumentation and control",
            60,
            88,
            "elec",
            r"instrument|\bplc\b|scada|sensor|control system|automation|cctv"
            r"|data (cable|network)",
            {"Technician": 4, "Helper": 2},
            {"Nos": 5, "m": 150},
        ),
        _stage(
            "road",
            "Roads and paving",
            55,
            90,
            "earth",
            r"road|pav(e|ing)|bitum|asphalt|kerb|interlock|\bwmm\b|\bgsb\b|\bdbm\b|\bbc\b"
            r"|boundary|fencing",
            {"Machine operator": 3, "Mason": 2, "Helper": 10},
            {"sqm": 500, "cum": 80, "MT": 100, "Rmt": 60},
        ),
        _stage(
            "finish",
            "Finishes, doors and painting",
            60,
            93,
            "mason",
            r"paint|tile|tiling|floor|door|window|glaz|alumin|false ceiling|granite|marble"
            r"|kota|putty|cladding|roof|sheet",
            {"Mason": 3, "Painter": 4, "Carpenter": 2, "Helper": 6},
            {"sqm": 35, "Rmt": 30, "Nos": 4, "MT": 0.8},
        ),
        _stage(
            "other",
            "Other BOQ works",
            20,
            85,
            "prelim",
            r"(?!)",
            {"Skilled worker": 3, "Helper": 5},
            {},
        ),
        _stage(
            "test",
            "Testing and commissioning",
            86,
            97,
            "elec",
            r"testing|commission",
            {"Technician": 4, "Helper": 4},
            {},
        ),
        _stage(
            "hand",
            "Snags and handover",
            95,
            100,
            "test",
            r"handover|as.?built",
            {"Supervisor": 2, "Helper": 4},
            {},
        ),
    )
}

# Which stage is tried first: "waterproofing of the concrete roof" is waterproofing.
_ORDER = [
    "demol",
    "water",
    "found",
    "road",
    "earth",
    "steel",
    "rcc",
    "mason",
    "hvac",
    "inst",
    "pipe",
    "elec",
    "equip",
    "finish",
    "test",
    "hand",
    "prelim",
]


def stage_of(words: str) -> str:
    if re.search("scaffold", words, re.I):
        return "other"
    return next((key for key in _ORDER if STAGES[key].words.search(words)), "other")


# Days from order to delivery, by kind of material.
_LEAD = {
    "Structural Steel": 25,
    "Reinforcement Steel": 15,
    "Cement": 7,
    "Cables & Conductors": 35,
    "Aluminium & Copper": 20,
    "Piping & Fittings": 40,
    "Valves": 60,
    "Pumps": 80,
    "Transformers & Switchgear": 110,
    "Motors & Drives": 55,
    "Bearings & Power Transmission": 20,
    "Hydraulics & Pneumatics": 60,
    "Automation & Controls": 70,
    "Tools & Consumables": 10,
}
_KINDS = (
    (r"tmt|reinforc", "Reinforcement Steel"),
    (r"structural|ms steel", "Structural Steel"),
    (r"^(opc |ppc )?cement|ready.?mix", "Cement"),
    (r"cable|conductor", "Cables & Conductors"),
    (r"valve", "Valves"),
    (r"pump", "Pumps"),
    (r"transformer|panel|switch ?gear", "Transformers & Switchgear"),
    (r"\bplc\b|scada|sensor", "Automation & Controls"),
    (r"motor|\bvfd\b", "Motors & Drives"),
    (r"bearing|gear ?box", "Bearings & Power Transmission"),
    (r"hydraulic|pneumatic", "Hydraulics & Pneumatics"),
    (r"pipe|fitting", "Piping & Fittings"),
)


def category_of(description: str) -> str:
    found = (name for words, name in _KINDS if re.search(words, description, re.I))
    return next(found, "Civil materials")


def lead_of(category: str) -> int:
    return _LEAD.get(category, 10)
