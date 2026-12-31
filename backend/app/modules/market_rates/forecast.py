"""The price forecast of Market Rate Intelligence, month by month and for the next year.

One statistical model answers both, so the two views never disagree (founder, 31 Dec 2026:
"from the last 5 years' prices, expect the next year's"):

    expected index = latest index, growing at HALF the average yearly change of the last
                     five years, held between 85 % and 120 % of the latest index

The next year is the average of its expected months. The model was chosen by replaying
2017-2026 on the official figures of all 33 materials: at twelve months it missed by 7.6 %
on average, against 9.8 % for a straight line through the last 18 months (the model used
before) and more for a straight line through five yearly averages. The full five-year change
missed by more than half of it: prices rarely repeat all of their past growth.

`typical_miss_pct` is the same replay for one material: how far the model would have been
from what really happened. `low` and `high` are the expected figure less and plus that much;
they are a usual distance, not a limit. A statistical model, not a language model.
"""

from __future__ import annotations

from datetime import date
from typing import Any

Points = list[tuple[date, float]]

YEARS = 5
MONTHS_AHEAD = 12
LOW, HIGH = 0.85, 1.2
ENOUGH_MONTHS = 6  # a year with fewer months than this is not yet compared
REPLAY_YEARS = 5
REPLAY_MONTHS = 36
METHOD = (
    "the latest figure, growing at half the average yearly change of the last five years,"
    " held between 85 % and 120 % of the latest figure; a statistical model, not a language"
    " model"
)


def shift(m: date, by: int) -> date:
    i = m.year * 12 + m.month - 1 + by
    return date(i // 12, i % 12 + 1, 1)


def pct(now: float, before: float | None) -> float | None:
    return round((now - before) / before * 100, 1) if before else None


def _mean(values: list[float]) -> float:
    return sum(values) / len(values)


def yearly_change(points: Points) -> tuple[float, int]:
    """The average yearly change over up to the last five years, and how many years it
    compares. Each year is twelve months counted back from the latest, so no year is part."""
    by_month = dict(points)
    end = points[-1][0]
    averages: list[float] = []
    for y in range(YEARS):
        year = [by_month.get(shift(end, -12 * y - k)) for k in range(12)]
        if any(v is None for v in year):
            break
        averages.append(_mean([v for v in year if v is not None]))
    if len(averages) < 2:
        return 0.0, len(averages)
    return float((averages[0] / averages[-1]) ** (1 / (len(averages) - 1)) - 1), len(averages)


def _path(points: Points, months: int) -> list[tuple[date, float]]:
    end, latest = points[-1]
    growth = 1 + yearly_change(points)[0] / 2
    return [
        (shift(end, k), min(max(latest * growth ** (k / 12), latest * LOW), latest * HIGH))
        for k in range(1, months + 1)
    ]


def next_months(points: Points, months: int = MONTHS_AHEAD) -> list[dict[str, Any]]:
    if not points:
        return []
    return [{"month": m, "value": round(v, 1)} for m, v in _path(points, months)]


def _target_year(end: date) -> int:
    """The year to expect: the one after the last year with enough months to compare."""
    return end.year + (1 if end.month >= ENOUGH_MONTHS else 0)


def _year_average(points: Points, year: int) -> float:
    """The year's average: its official months so far and the expected ones."""
    known = [v for m, v in points if m.year == year]
    end = points[-1][0]
    ahead = (year - end.year) * 12 + 12 - end.month
    return _mean(known + [v for m, v in _path(points, ahead) if m.year == year])


def _miss_by_month(points: Points, months: int) -> dict[int, float]:
    """For 1..`months` ahead: the model's average miss (a fraction) over the last three
    years of starting points."""
    out: dict[int, list[float]] = {}
    actual = dict(points)
    first = max(24, len(points) - REPLAY_MONTHS - 1)
    for n in range(first, len(points)):
        for k, (m, v) in enumerate(_path(points[:n], months), start=1):
            if m in actual:
                out.setdefault(k, []).append(abs(v / actual[m] - 1))
    return {k: _mean(misses) for k, misses in out.items() if len(misses) >= ENOUGH_MONTHS}


def _miss_by_year(points: Points) -> tuple[float | None, list[dict[str, Any]]]:
    """The model asked in the same month of earlier years, and what then happened."""
    end = points[-1][0]
    replays: list[dict[str, Any]] = []
    misses: list[float] = []
    for back in range(1, REPLAY_YEARS + 1):
        known = [p for p in points if p[0] <= shift(end, -12 * back)]
        if len(known) < 24:
            break
        year = _target_year(known[-1][0])
        actual = [v for m, v in points if m.year == year]
        if len(actual) < ENOUGH_MONTHS:
            continue
        expected, real = _year_average(known, year), _mean(actual)
        misses.append(abs(expected / real - 1))
        replays.append(
            {
                "year": year,
                "expected": round(expected, 1),
                "actual": round(real, 1),
                "miss_pct": pct(expected, real),
                "months": len(actual),
            }
        )
    return (_mean(misses) if len(misses) >= 2 else None), replays[::-1]


def _around(value: float, miss: float | None) -> dict[str, Any]:
    return {
        "value": round(value, 1),
        "low": None if miss is None else round(value * (1 - miss), 1),
        "high": None if miss is None else round(value * (1 + miss), 1),
        "typical_miss_pct": None if miss is None else round(miss * 100, 1),
    }


def by_month(points: Points, *, months: int = MONTHS_AHEAD) -> list[dict[str, Any]]:
    """Each coming month, beside the latest month and the same month a year before it."""
    if not points:
        return []
    latest, known = points[-1][1], dict(points)
    misses = _miss_by_month(points, months)
    return [
        {
            "month": m,
            **_around(v, misses.get(k)),
            "change_from_latest_pct": pct(v, latest),
            "same_month_last_year": known.get(shift(m, -12)),
            "change_12_months_pct": pct(v, known.get(shift(m, -12))),
        }
        for k, (m, v) in enumerate(_path(points, months), start=1)
    ]


def _years(points: Points) -> list[dict[str, Any]]:
    """Up to five calendar years before the expected one, oldest first."""
    target = _target_year(points[-1][0])
    out: list[dict[str, Any]] = []
    for year in range(target - YEARS - 1, target):
        values = [v for m, v in points if m.year == year]
        if len(values) < ENOUGH_MONTHS:
            continue
        average = _mean(values)
        before = out[-1]["_average"] if out else None
        out.append(
            {
                "year": year,
                "average": round(average, 1),
                "low": min(values),
                "high": max(values),
                "months": len(values),
                "complete": len(values) == 12,
                "change_pct": pct(average, before),
                "_average": average,
            }
        )
    return [{k: v for k, v in y.items() if k != "_average"} for y in out[-YEARS:]]


def by_year(points: Points) -> dict[str, Any]:
    """The last five years side by side, and the year they lead to."""
    years = _years(points)
    change, compared = yearly_change(points)
    target = _target_year(points[-1][0])
    miss, replays = _miss_by_year(points)
    expected = _year_average(points, target)
    moves = [y for y in years if y["change_pct"] is not None]
    last = years[-1]["average"] if years else None
    return {
        "years": years,
        "comparison": {
            "years_compared": compared,
            "average_yearly_change_pct": round(change * 100, 1) if compared >= 2 else None,
            "years_up": sum(y["change_pct"] > 0 for y in moves),
            "years_down": sum(y["change_pct"] < 0 for y in moves),
            "biggest_rise": max(moves, key=lambda y: y["change_pct"], default=None),
            "biggest_fall": min(moves, key=lambda y: y["change_pct"], default=None),
        },
        "expected": {
            "year": target,
            **_around(expected, miss),
            "official_months": sum(m.year == target for m, _ in points),
            "change_from_last_year_pct": pct(expected, last),
            "change_from_latest_pct": pct(expected, points[-1][1]),
        },
        "past_forecasts": replays,
    }
