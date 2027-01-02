"""One more project of the larger company, made from its BOQ: costs and margin, the company's
own rules, a BOQ change, the schedule, the work done and the bills to the client. The other two
projects were begun before the company had a BOQ in the system, and they stay as they are."""

from __future__ import annotations

from app.demo.people import EPC
from app.demo.seed import Filler, day, deliver

CODE, MONTHS, BEGAN = "EPC-003", 9, -130
# What the client's tender listed: description, unit, quantity, rate in rupees, share done.
LINES: tuple[tuple[str, str, int, int, int], ...] = (
    ("Earth work excavation in ordinary soil for foundations up to 1.5 m", "Cum", 2400, 320, 100),
    ("Providing and laying PCC M10 grade under footings, 100 mm thick", "Cum", 260, 6200, 100),
    ("Providing and laying RCC M25 grade concrete in footings and pedestals",
     "Cum", 980, 8900, 100),
    ("Providing and fixing TMT reinforcement Fe500D", "MT", 96, 84000, 92),
    ("Centering and shuttering for footings, pedestals and plinth beams", "Sqm", 4100, 540, 90),
    ("Fabrication and erection of structural steel columns and rafters", "MT", 210, 112000, 45),
    ("Providing and fixing pre-painted roofing sheets with accessories", "Sqm", 6800, 980, 0),
    ("Brick work in cement mortar 1:6 for the perimeter wall", "Cum", 340, 7400, 30),
    ("12 mm thick cement plaster 1:4 on brick work, both faces", "Sqm", 3900, 310, 0),
    ("Providing and laying RCC M30 grade concrete in the industrial floor, 150 mm",
     "Cum", 1020, 9600, 0),
    ("Supplying and laying LT cable 3.5C x 185 sqmm with terminations", "Rmt", 1400, 1950, 0),
    ("Painting of structural steel with two coats of epoxy paint", "Sqm", 5200, 260, 0),
)  # fmt: skip
CONTRACT = (
    "Contract for the Savli warehouse. The contractor shall complete the whole of the works "
    "within 9 months of the date of start. The contractor shall submit the bar bending schedule "
    "within 15 days of the start. The structural steel shall be erected within 180 days of the "
    "start. The client shall pay each running bill within 45 days of its certification.\n"
)


def fill(f: Filler) -> None:
    rows = "\n".join(
        f'{n},"{text}",{unit},{quantity},{rate},{quantity * rate}'
        for n, (text, unit, quantity, rate, _) in enumerate(LINES, 1)
    )
    sheet = ("Item,Description,Unit,Qty,Rate,Amount\n" + rows).encode()
    read = f.call(
        "admin", "POST", "costing/drafts", files={"file": ("Savli BOQ R0.csv", sheet, "text/csv")}
    )
    made = f.post(
        "admin",
        f"costing/drafts/{read['id']}/project",
        code=CODE,
        name="Savli Logistics Warehouse",
        business_model="epc",
        duration_months=MONTHS,
        start_date=day(BEGAN),
        client="Vadodara Logistics Park LLP",
        state="Gujarat",
        location="GIDC Savli, Vadodara, Gujarat",
    )["project_id"]
    f.ids[CODE] = made
    for person in f.firm.people:
        if person.role in ("project_manager", "engineer_in_charge") and EPC in person.projects:
            f.post(
                "admin",
                f"projects/{made}/team",
                user_id=f.ids[person.key],
                project_role=person.role,
            )
    _rules(f)
    _changes(f, made)
    _schedule(f, made)
    _bills(f, made)
    _use(f, made)
    deliver()
    print("Project", CODE, "from its BOQ")


def _rules(f: Filler) -> None:
    for agree, rule in (
        (True, {"kind": "waste", "words": "tmt, reinforcement", "amount": "3"}),
        (True, {"kind": "waste", "words": "concrete", "amount": "2"}),
        (False, {"kind": "price", "words": "cement", "item": "Cement", "unit": "bag",
                 "rate_paise": 38000, "note": "Above this, ask the plant for a direct rate"}),
    ):  # fmt: skip
        f.post("engineer", "costing/rules", agree=agree, **rule)


def _changes(f: Filler, made: str) -> None:
    """One extra item, which waits for its approval."""
    f.post(
        "manager",
        f"costing/projects/{made}/extras",
        description="Plinth protection, 75 mm PCC around the building",
        unit="Sqm",
        quantity="420",
        rate_paise=68000,
    )


def _schedule(f: Filler, made: str) -> None:
    at = f"schedule/projects/{made}"
    plan = f.post("admin", f"{at}/draft", start_date=day(BEGAN), months=MONTHS)
    f.call(
        "admin",
        "POST",
        f"{at}/documents",
        files={"file": ("Contract R0.txt", CONTRACT.encode(), "text/plain")},
    )
    f.post("admin", f"{at}/baseline")
    for a in plan["activities"]:
        planned = a.get("planned_percent") or 0
        if planned:
            # The steel is late; the rest is about where it should be.
            behind = 25 if "steel" in a["name"].lower() else 4
            f.call(
                "admin",
                "PATCH",
                f"{at}/activities/{a['id']}",
                json={"percent": 100 if planned >= 100 else max(int(planned) - behind, 5)},
            )


def _bills(f: Filler, made: str) -> None:
    at = f"client-billing/projects/{made}"
    lines = f.call("accounts", "GET", at)["lines"]
    for part, billed, status in ((40, -75, "paid"), (75, -40, "certified"), (100, -6, None)):
        work = []
        for line, (_, _, quantity, _, share) in zip(lines, LINES, strict=True):
            work.append({"line_id": line["id"], "done": str(quantity * share * part // 10_000)})
        f.put("accounts", f"{at}/work", lines=work)
        bill = f.post("accounts", f"{at}/bills", bill_date=day(billed))
        step = f"client-billing/bills/{bill['id']}/status"
        if status:
            agreed = bill["value_paise"] * 97 // 100
            f.post("accounts", step, status="certified", certified_paise=agreed)
        if status == "paid":
            f.post("accounts", step, status="paid")


def _use(f: Filler, made: str) -> None:
    """What the site used so far: mostly by the norm, one material well above it."""
    at = f"reconciliation/projects/{made}"
    rows = []
    for m in f.call("site", "GET", at)["materials"]:
        name = m["name"].lower()
        done = 90 if "wire" in name or "tmt" in name else 50 if "concrete" in name else 0
        if done:
            share = 112 if "wire" in name else 101
            used = float(m["needed"]) * done * share / 10_000
            rows.append({"key": m["key"], "done_percent": str(done), "used": f"{used:.3f}"})
    if rows:
        f.put("site", at, materials=rows)
