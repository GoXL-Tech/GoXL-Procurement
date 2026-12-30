"""The materials Market Rate Intelligence follows, and where their prices come from.

Free and official sources only (founder, 8 Dec 2026). Today that is one source: the
Wholesale Price Index of the Office of the Economic Adviser, DPIIT, Ministry of Commerce &
Industry — a monthly index per item, base 2022-23 = 100, published around the 14th of each
month for the month before. The two latest months are provisional and are revised in the
next file.

The source replaced its 2011-12 series (which ends at April 2026) with the 2022-23 series,
which starts at April 2023. The new series reuses old item codes for *different* items:
1313020003 was plain bricks and is now refractory cement. So each material here keeps the
code this suite has always used (`Commodity.code`: companies' links and the API use it),
and `OFFICIAL_ITEM` says which item of the new series gives its figures. The reader checks
the item's code and its name, so a code that changes meaning again is reported missing, never
read as another material.

An index is not a rupee rate: it tells how much the price has moved (an index of 132.7 means
32.7 % above the 2022-23 average price). That is what this screen shows.

The groups are Past Data & Forecast's categories (`reporting.history.KEYWORDS`), so the two
screens read side by side; "Civil Materials" is added for items Past Data files under
"Tools & Consumables".
"""

from __future__ import annotations

from dataclasses import dataclass

WPI_2011 = "wpi"  # the 2011-12 series: files loaded before the change stay readable
WPI = "wpi_2022_23"


@dataclass(frozen=True)
class Source:
    key: str
    name: str
    publisher: str
    url: str
    measure: str
    frequency: str
    note: str


_NAME = "Wholesale Price Index (WPI), item-wise monthly index"
_PUBLISHER = "Office of the Economic Adviser, DPIIT, Ministry of Commerce & Industry"
_NOTE = "Figures for the latest two months are provisional and are revised next month."

SOURCES = {
    WPI: Source(
        key=WPI,
        name=_NAME,
        publisher=_PUBLISHER,
        url="https://eaindustry.nic.in/download_data_2223.asp",
        measure="index (2022-23 = 100)",
        frequency="monthly",
        note=_NOTE,
    ),
    WPI_2011: Source(
        key=WPI_2011,
        name=_NAME,
        publisher=_PUBLISHER,
        url="https://eaindustry.nic.in/download_data_1112.asp",
        measure="index (2011-12 = 100)",
        frequency="monthly",
        note=_NOTE,
    ),
}


@dataclass(frozen=True)
class Commodity:
    code: str  # this suite's own code for the material; never changes
    name: str
    group: str


BASKET: tuple[Commodity, ...] = (
    Commodity("1313050003", "Ordinary Portland cement (OPC)", "Cement"),
    Commodity("1313050005", "Pozzolana cement (PPC)", "Cement"),
    Commodity("1313050004", "Slag cement", "Cement"),
    Commodity("1313050006", "White cement", "Cement"),
    Commodity("1314040000", "Mild steel long products (TMT, bars, rods)", "Reinforcement Steel"),
    Commodity("1314040001", "MS wire rods", "Reinforcement Steel"),
    Commodity("1314040002", "MS bright bars", "Reinforcement Steel"),
    Commodity("1314040004", "Angles, channels and sections", "Structural Steel"),
    Commodity("1315010002", "MS flats and sheets", "Structural Steel"),
    Commodity("1315010005", "Steel structures", "Structural Steel"),
    Commodity("1315010001", "Steel pipes, tubes and poles", "Structural Steel"),
    Commodity("1314090001", "Copper metal", "Aluminium & Copper"),
    Commodity("1314090003", "Aluminium metal", "Aluminium & Copper"),
    Commodity("1314090012", "Aluminium ingot", "Aluminium & Copper"),
    Commodity("1314090002", "Zinc metal", "Aluminium & Copper"),
    Commodity("1317040003", "Electric wires and cables", "Cables & Conductors"),
    Commodity("1317040001", "PVC insulated cable", "Cables & Conductors"),
    Commodity("1317040005", "Aluminium / alloy conductor", "Cables & Conductors"),
    Commodity("1317040007", "Copper wire", "Cables & Conductors"),
    Commodity("1314080001", "Galvanised iron (GI) pipes", "Piping & Fittings"),
    Commodity("1318010002", "Industrial valves", "Valves"),
    Commodity("1318030001", "Centrifugal pumps", "Pumps"),
    Commodity("1317010004", "Transformers", "Transformers & Switchgear"),
    Commodity("1202000005", "High-speed diesel (HSD)", "Fuel & Lubricants"),
    Commodity("1202000008", "Furnace oil", "Fuel & Lubricants"),
    Commodity("1202000007", "Bitumen", "Fuel & Lubricants"),
    Commodity("1313020003", "Plain bricks", "Civil Materials"),
    Commodity("1313070002", "Stone chips (aggregate)", "Civil Materials"),
    Commodity("1313060004", "Concrete blocks", "Civil Materials"),
    Commodity("1313020002", "Ceramic / vitrified tiles", "Civil Materials"),
    Commodity("1310050001", "Paint", "Civil Materials"),
    Commodity("1307020001", "Plywood and block boards", "Civil Materials"),
    Commodity("1313010001", "Sheet glass", "Civil Materials"),
)
BY_CODE = {c.code: c for c in BASKET}
GROUPS = tuple(dict.fromkeys(c.group for c in BASKET))

# Which item of the 2022-23 series gives each material its figures: our code, then the
# source's code and official name. Where the new series has no item of the same name the
# nearest one is used: mild steel bars and rods for TMT, copper rods for copper wire, all
# pumps for centrifugal pumps, and one item for two materials (aluminium metal and ingot;
# wires and PVC cable; steel pipes and GI pipes).
OFFICIAL_ITEM: dict[str, tuple[str, str]] = {
    "1313050003": ("1313050003", "Ordinary Portland Cement (OPC)"),
    "1313050005": ("1313050004", "Portland Pozzolana Cement (PPC)"),
    "1313050004": ("1313050005", "Dry slag/slag Cement"),
    "1313050006": ("1313050008", "White cement"),
    "1314040000": ("1314010014", "Bars and Rods of Mild steel"),
    "1314040001": ("1314010028", "Wire Rod (Electrod / Mild Steel / Alloy Steel)"),
    "1314040002": ("1314010016", "Mild Steel Bright Rectangular Bars"),
    "1314040004": (
        "1314010019",
        "Hot-Rolled Structural Angles, Shapes, Sections, Beams, Channels, and "
        "Girders of Iron and Non-Alloy Steel",
    ),
    "1315010002": ("1314010029", "Mild steel (MS) flats & sheets"),
    "1315010005": ("1315010002", "Steel structures"),
    "1315010001": ("1314030008", "Pipes, tubes & casing of steel/iron"),
    "1314090001": ("1314020002", "Copper cathodes and sections of cathodes"),
    "1314090003": (
        "1314020004",
        "Aluminium Semi-Finished Products (Ingots, Billets, and Wire Bars)",
    ),
    "1314090012": (
        "1314020004",
        "Aluminium Semi-Finished Products (Ingots, Billets, and Wire Bars)",
    ),
    "1314090002": ("1314020007", "Non-Alloyed Zinc"),
    "1317040003": ("1317040001", "Electric Wires & Cables"),
    "1317040001": ("1317040001", "Electric Wires & Cables"),
    "1317040005": ("1317040002", "Aluminium Conductor"),
    "1317040007": ("1315080004", "Copper bars, rods & wire rods"),
    "1314080001": ("1314030008", "Pipes, tubes & casing of steel/iron"),
    "1318010002": ("1318030006", "Valves (incl. Industrial Valve)"),
    "1318030001": ("1318030003", "Pumps of all types with or without motor"),
    "1317010004": ("1317010003", "Transformers/ Transformers (PDT and special type)"),
    "1202000005": ("1202010005", "High Speed Diesel (HSD)"),
    "1202000008": ("1202010008", "Furnace Oil"),
    "1202000007": ("1202010007", "Bitumen"),
    "1313020003": ("1313020004", "Plain bricks"),
    "1313070002": ("1313070002", "Stone chip"),
    "1313060004": ("1313050006", "Cement block (concrete)"),
    "1313020002": ("1313020001", "Ceramic tiles"),
    "1310050001": ("1310050001", "Paint/Colour"),
    "1307020001": ("1307020002", "Plywood board"),
    "1313010001": ("1313010004", "Raw Glass and Glass Sheets"),
}
