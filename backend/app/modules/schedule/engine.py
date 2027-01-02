"""The schedule's arithmetic, with no database: dates, months, materials, people, progress.

Days are whole numbers from the start date. An activity's work is spread evenly over its
days, which is what a monthly plan needs and all that a BOQ can support.
"""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from app.modules.schedule.stages import (
    BUY_DAYS,
    GANG_DAY_PAISE,
    STAGES,
    category_of,
    lead_of,
    stage_of,
)

MONTH_DAYS = 30.4
DELAYED = 10  # points behind the plan before an activity is called delayed
ORDER_LATE = {"back_to_back": 45, "labour": 30}  # days an order goes out before the work


@dataclass
class Need:
    key: str
    description: str
    unit: str
    quantity: Decimal
    category: str
    consumable: bool


@dataclass
class Line:
    id: str
    stage: str
    name: str
    unit: str
    quantity: Decimal
    line_type: str
    value_paise: int
    labour_paise: int
    needs: list[Need]
    labour_assumed: bool = False


@dataclass
class Activity:
    id: str
    stage: str
    name: str
    start: int
    days: int
    follows: str | None = None
    lag: int = 0
    lines: list[str] = field(default_factory=list)
    gangs: int | None = None
    percent: int = 0
    started_on: dt.date | None = None
    milestone: bool = False
    base_start: int | None = None
    base_days: int | None = None

    @property
    def end(self) -> int:
        return self.start + self.days


@dataclass(frozen=True)
class Month:
    label: str  # YYYY-MM
    first: int
    after: int


def total_days(months: int) -> int:
    return round(months * MONTH_DAYS)


def from_boq(boq: dict[str, Any]) -> list[Line]:
    out = []
    for line in boq["lines"]:
        short = f"{line['name']} {line['parent']}"
        stage = stage_of(short)
        if stage == "other":
            stage = stage_of(f"{short} {line['section']} {line['description']}"[:440])
        quantity = line["quantity"]
        out.append(
            Line(
                id=str(line["id"]),
                stage=stage,
                name=line["name"],
                unit=line["unit"],
                quantity=quantity,
                line_type=line["line_type"],
                value_paise=round(quantity * line["rate_paise"]),
                labour_paise=0
                if line["line_type"] == "sup"
                else round(quantity * line["labour_paise"]),
                needs=[
                    Need(
                        n["key"],
                        n["description"],
                        n["unit"],
                        n["quantity"],
                        "Tools & Consumables" if n["consumable"] else category_of(n["description"]),
                        n["consumable"],
                    )
                    for n in line["needs"]
                ],
            )
        )
    return out


def from_items(items: list[dict[str, Any]]) -> list[Line]:
    """A project that was not made from a BOQ: its approved materials and services are its
    lines. Nobody has said what fitting a material costs, so 12% of it is assumed."""
    out = []
    for item in items:
        quantity = Decimal(item["quantity"])
        value = round(quantity * (item["rate_paise"] or 0))
        service = item["service"]
        need = Need(
            item["code"],
            item["description"],
            item["unit"],
            quantity,
            category_of(item["description"]),
            False,
        )
        out.append(
            Line(
                id=str(item["id"]),
                stage=stage_of(item["description"]),
                name=item["description"],
                unit=item["unit"],
                quantity=quantity,
                line_type="lab" if service else "sl",
                value_paise=value,
                labour_paise=value if service else round(value * 0.12),
                needs=[] if service else [need],
                labour_assumed=not service,
            )
        )
    return out


# -- drafting and moving ----------------------------------------------------------------------


def draft(lines: list[Line], months: int, new_id: Any) -> list[Activity]:
    whole = total_days(months)
    by: dict[str, list[str]] = {"prelim": [], "test": [], "hand": []}
    for line in lines:
        by.setdefault(line.stage, []).append(line.id)
    made: dict[str, Activity] = {}
    for key, stage in STAGES.items():
        if key in by:
            begins, ends = round(whole * stage.begins / 100), round(whole * stage.ends / 100)
            made[key] = Activity(
                id=str(new_id()),
                stage=key,
                name=stage.name,
                start=begins,
                days=max(1, ends - begins),
                lines=by[key],
            )
    for key, activity in made.items():
        before = STAGES[key].after
        while before and before not in made:
            before = STAGES[before].after
        if before:
            activity.follows = made[before].id
            activity.lag = activity.start - made[before].end
    return list(made.values())


def flow(activities: list[Activity]) -> None:
    """Move what follows an activity when that activity moves."""
    by = {a.id: a for a in activities}
    settled: set[str] = set()

    def settle(activity: Activity, seen: frozenset[str]) -> None:
        if activity.id in settled:
            return
        before = by.get(activity.follows or "")
        if before is not None and before.id not in seen:
            settle(before, seen | {activity.id})
            activity.start = max(0, before.end + activity.lag)
        settled.add(activity.id)

    for activity in activities:
        settle(activity, frozenset())


def follows_itself(activities: list[Activity], activity: str, before: str) -> bool:
    by = {a.id: a.follows for a in activities}
    at: str | None = before
    for _ in range(len(activities) + 1):
        if at is None:
            return False
        if at == activity:
            return True
        at = by.get(at)
    return True


def rescale(activities: list[Activity], before: int, after: int) -> None:
    share = total_days(after) / total_days(before)
    for a in activities:
        a.start = round(a.start * share)
        a.days = max(1, round(a.days * share))
        a.lag = round(a.lag * share)
    flow(activities)


def place(lines: list[Line], activities: list[Activity]) -> list[Line]:
    """Put lines a BOQ change added on the activity of their stage. Returns those that fit
    none."""
    placed = {x for a in activities for x in a.lines}
    left = []
    for line in lines:
        if line.id in placed:
            continue
        home = next((a for a in activities if a.stage == line.stage and not a.milestone), None)
        if home is None:
            left.append(line)
        else:
            home.lines = [*home.lines, line.id]
    return left


# -- what a schedule says ---------------------------------------------------------------------


class Plan:
    def __init__(
        self, start: dt.date, months: int, activities: list[Activity], lines: list[Line]
    ) -> None:
        self.start, self.months, self.activities = start, months, activities
        self.by = {line.id: line for line in lines}
        self.whole = total_days(months)
        self.finish = max((a.end for a in activities if not a.milestone), default=0)
        self.calendar = self._calendar()
        self.people = {a.id: self._gangs(a) for a in activities}

    def date(self, day: int) -> dt.date:
        return self.start + dt.timedelta(days=day)

    def day(self, date: dt.date) -> int:
        return (date - self.start).days

    def lines_of(self, a: Activity) -> list[Line]:
        return [self.by[x] for x in a.lines if x in self.by]

    def _calendar(self) -> list[Month]:
        last = self.date(max(self.whole, self.finish) - 1)
        out, at = [], self.start.replace(day=1)
        while at <= last:
            after = (at + dt.timedelta(days=32)).replace(day=1)
            out.append(Month(at.strftime("%Y-%m"), self.day(at), self.day(after)))
            at = after
        return out

    def shares(self, a: Activity) -> list[float]:
        return [max(0, min(a.end, m.after) - max(a.start, m.first)) / a.days for m in self.calendar]

    def value(self, a: Activity) -> int:
        return sum(line.value_paise for line in self.lines_of(a))

    # buying, delivery and site work for one activity
    def windows(self, a: Activity) -> dict[str, Any]:
        needs = [n for line in self.lines_of(a) for n in line.needs]
        lead = max((lead_of(n.category) for n in needs if not n.consumable), default=0)
        if not needs:
            return {"lead_days": None, "buy": None, "deliver": None}
        arrive = a.start - lead
        return {
            "lead_days": lead,
            "buy": [self.date(arrive - BUY_DAYS).isoformat(), self.date(arrive).isoformat()],
            "deliver": [self.date(arrive).isoformat(), self.date(a.start).isoformat()],
        }

    def _gang_days(self, line: Line, stage: str) -> float:
        if line.line_type == "sup":
            return 0.0
        people = sum(STAGES[stage].gang.values())
        by_value = line.labour_paise / (people * GANG_DAY_PAISE)
        output = STAGES[stage].output.get(line.unit)
        if not output or line.line_type == "b2b" or line.labour_assumed:
            return by_value
        by_quantity = float(line.quantity) / output
        # One unit can hide very different work, so quantity alone does not go far beyond
        # what the labour value supports.
        return min(by_quantity, by_value * 3) if by_value > 0 else by_quantity

    def _gangs(self, a: Activity) -> dict[str, Any]:
        days = sum(self._gang_days(line, a.stage) for line in self.lines_of(a))
        gangs = a.gangs
        if gangs is None:
            gangs = 0 if a.milestone else max(1, math.ceil(days / max(1, a.days * 6 / 7)))
        gang = STAGES[a.stage].gang
        return {
            "gang": [{"trade": t, "people": n} for t, n in gang.items()],
            "gang_days": round(days, 1),
            "gangs": gangs,
            "people": gangs * sum(gang.values()),
        }

    def manpower(self) -> list[dict[str, Any]]:
        trades: dict[str, list[float]] = {}
        for a in self.activities:
            gangs = self.people[a.id]["gangs"]
            for trade, people in STAGES[a.stage].gang.items():
                row = trades.setdefault(trade, [0.0] * len(self.calendar))
                for i, m in enumerate(self.calendar):
                    here = max(0, min(a.end, m.after) - max(a.start, m.first))
                    row[i] += gangs * people * here / (m.after - m.first)
        return [
            {"trade": t, "by_month": [round(v) for v in row]}
            for t, row in trades.items()
            if any(round(v) for v in row)
        ]

    def materials(self) -> list[dict[str, Any]]:
        found: dict[tuple[str, str], dict[str, Any]] = {}
        for a in self.activities:
            shares = self.shares(a)
            for line in self.lines_of(a):
                for n in line.needs:
                    row = found.setdefault(
                        (n.description, n.unit),
                        {
                            "key": n.key,
                            "description": n.description,
                            "unit": n.unit,
                            "category": n.category,
                            "consumable": n.consumable,
                            "total": Decimal(0),
                            "first": a.start,
                            "months": [0.0] * len(self.calendar),
                        },
                    )
                    row["total"] += n.quantity
                    row["first"] = min(row["first"], a.start)
                    for i, share in enumerate(shares):
                        row["months"][i] += float(n.quantity) * share
        rows = []
        for row in found.values():
            lead = lead_of(row["category"])
            rows.append({**row, "lead_days": lead, "order_day": row["first"] - lead - BUY_DAYS})
        return sorted(rows, key=lambda r: (r["order_day"], r["description"]))

    def work(self) -> list[dict[str, Any]]:
        rows = []
        for a in self.activities:
            units: dict[str, Decimal] = {}
            for line in self.lines_of(a):
                if line.unit and line.unit.lower() not in ("ls", "lot", "job"):
                    units[line.unit] = units.get(line.unit, Decimal(0)) + line.quantity
            shares = self.shares(a)
            rows += [
                {
                    "activity": a.name,
                    "unit": unit,
                    "total": str(total),
                    "by_month": [round(float(total) * s, 1) for s in shares],
                }
                for unit, total in units.items()
            ]
        return rows

    def value_by_month(self) -> list[int]:
        out = [0.0] * len(self.calendar)
        for a in self.activities:
            value = self.value(a)
            for i, share in enumerate(self.shares(a)):
                out[i] += value * share
        return [round(v) for v in out]

    def orders(self) -> list[dict[str, Any]]:
        """The work orders to place: subcontracts, and labour for the rest."""
        rows = []
        for a in self.activities:
            lines = self.lines_of(a)
            split = (
                ("back_to_back", [x for x in lines if x.line_type == "b2b"], "value_paise"),
                ("labour", [x for x in lines if x.line_type not in ("b2b", "sup")], "labour_paise"),
            )
            for kind, those, worth in split:
                value = sum(getattr(x, worth) for x in those)
                if value > 0:
                    rows.append(
                        {
                            "activity": a.name,
                            "kind": kind,
                            "lines": len(those),
                            "value_paise": value,
                            "issue_day": a.start - ORDER_LATE[kind],
                            "from": self.date(a.start).isoformat(),
                            "to": self.date(a.end).isoformat(),
                            "people": self.people[a.id]["people"] if kind == "labour" else None,
                        }
                    )
        return sorted(rows, key=lambda r: int(str(r["issue_day"])))

    # -- progress ------------------------------------------------------------------------------

    def progress(self, a: Activity, at: int) -> dict[str, Any]:
        start = a.start if a.base_start is None else a.base_start
        days = a.days if a.base_days is None else a.base_days
        planned = round(max(0.0, min(1.0, (at - start) / days)) * 100)
        began = self.day(a.started_on) if a.started_on else start
        finish: int | None
        if a.percent >= 100:
            finish = None
        elif a.percent > 0 and at > began:
            finish = round(began + (at - began) * 100 / a.percent)
        else:
            finish = max(at, start) + days
        if a.percent >= 100:
            state = "done"
        elif planned == 0 and not a.percent:
            state = "not_due"
        elif a.percent + DELAYED < planned:
            state = "delayed"
        else:
            state = "behind" if a.percent < planned else "on_track"
        return {
            "baseline_start": self.date(start).isoformat(),
            "baseline_finish": self.date(start + days).isoformat(),
            "planned_percent": planned,
            "forecast_finish": self.date(min(finish, 40_000)).isoformat() if finish else None,
            "state": state,
        }

    def overall(self, at: int) -> dict[str, int]:
        planned = actual = weight = delayed = 0
        for a in self.activities:
            p = self.progress(a, at)
            w = self.value(a) or a.days
            weight += w
            planned += p["planned_percent"] * w
            actual += a.percent * w
            delayed += p["state"] == "delayed"
        whole = weight or 1
        return {
            "planned_percent": round(planned / whole),
            "actual_percent": round(actual / whole),
            "delayed": delayed,
        }


def advice(
    plan: Plan, limits: Iterable[dict[str, Any]], left_out: int, has_drawing: bool
) -> list[dict[str, str]]:
    """What the schedule itself shows, in words. Nothing here is a guess of a model."""
    out = []

    def say(tone: str, text: str) -> None:
        out.append({"tone": tone, "text": text})

    materials = plan.materials()
    early = [m for m in materials if m["order_day"] < 0 and not m["consumable"]]
    if early:
        say(
            "warn",
            f"{len(early)} material{'s need' if len(early) > 1 else ' needs'} buying to begin"
            f" before the project starts, first {early[0]['description'][:60]}.",
        )
    slow = [m for m in materials if m["lead_days"] >= 45][:3]
    if slow:
        names = ", ".join(f"{m['description'][:40]} ({m['lead_days']} days)" for m in slow)
        say("info", f"Slow to arrive: {names}.")
    totals = [sum(r["by_month"][i] for r in plan.manpower()) for i in range(len(plan.calendar))]
    peak = max(totals, default=0)
    if peak:
        month = dt.date.fromisoformat(f"{plan.calendar[totals.index(peak)].label}-01")
        say(
            "info",
            f"The most people on site is about {peak}, in {month:%B %Y}. Check the camp and the"
            " contractors can take them.",
        )
    if plan.finish > plan.whole:
        say(
            "warn",
            f"The schedule ends {plan.finish - plan.whole} days after the contract date. Shorten"
            " or overlap activities.",
        )
    for limit in limits:
        words = limit["label"]
        lowered = words.lower()
        if "complet" not in lowered and "handover" not in lowered:
            continue
        key = stage_of(words)
        one = next((a for a in plan.activities if a.stage == key and not a.milestone), None)
        if one is not None and key not in ("other", "hand"):
            end, name = one.end, one.name
        elif any(w in lowered for w in ("handover", "whole", "work", "project", "period")):
            end, name = plan.finish, "The schedule"
        else:
            continue
        if end > limit["days"]:
            say("warn", f"{name} ends {end - limit['days']} days after a limit: {words}.")
    if left_out:
        say("warn", f"{left_out} BOQ lines are on no activity. Add an activity or draft again.")
    if not has_drawing:
        say("info", "No drawing is uploaded, so the quantities come from the BOQ alone.")
    return out
