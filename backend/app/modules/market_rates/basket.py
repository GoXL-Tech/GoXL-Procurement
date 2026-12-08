"""The materials Market Rate Intelligence follows, and where their prices come from.

Free and official sources only (founder, 8 Dec 2026). Today that is one source: the
Wholesale Price Index of the Office of the Economic Adviser, DPIIT, Ministry of Commerce &
Industry — a monthly index per item, base 2011-12 = 100, published around the 14th of each
month for the month before. The two latest months are provisional and are revised in the
next file.

An index is not a rupee rate: it tells how much the price has moved (an index of 132.7 means
32.7 % above the 2011-12 average price). That is what this screen shows.

The groups are Past Data & Forecast's categories (`reporting.history.KEYWORDS`), so the two
screens read side by side; "Civil Materials" is added for items Past Data files under
"Tools & Consumables". The item codes are the source's own (column COMM_CODE).
"""

from __future__ import annotations

from dataclasses import dataclass

WPI = "wpi"


@dataclass(frozen=True)
class Source:
    key: str
    name: str
    publisher: str
    url: str
    measure: str
    frequency: str
    note: str


SOURCES = {
    WPI: Source(
        key=WPI,
        name="Wholesale Price Index (WPI), item-wise monthly index",
        publisher="Office of the Economic Adviser, DPIIT, Ministry of Commerce & Industry",
        url="https://eaindustry.nic.in/download_data_1112.asp",
        measure="index (2011-12 = 100)",
        frequency="monthly",
        note="Figures for the latest two months are provisional and are revised next month.",
    )
}


@dataclass(frozen=True)
class Commodity:
    code: str  # the source's COMM_CODE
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
