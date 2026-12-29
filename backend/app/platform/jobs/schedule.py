"""The scheduler: timed jobs that run by themselves.

Until now nothing in the suite ran on its own: reminders waited for a person to press send,
and the official price index waited for someone to download it. A module now registers a
timed job, and one operational command runs whatever is due:

    python -m app.cli run-scheduler           # once: run what is due, then stop
    python -m app.cli run-scheduler --loop    # keep running, checking every minute

Run the first from the server's scheduler every five minutes (cron `*/5 * * * *`), or the
second as a long-running worker. Running it more often never runs a job twice: a job's last
run is recorded in `scheduled_runs`, and a lock on its row means two schedulers running at
the same moment cannot both start it.

Two kinds of timed job:

* **For every company** - `each_company(name, when)` for a job registered with
  `@job(name, capability=...)`. It runs once per active buying company through `run_job`,
  so it runs in that company's own context and only where the company has the capability
  (ADR-0013). One company's failure is recorded and the others still run.
* **For every company, from a platform module** - `company_task(name, when, task)`:
  `task(db, org_id)` once per active buying company, in that company's own context. For a
  platform module (such as the Notification Center), which has no licence of its own to
  check; an optional module uses `each_company` so its licence is checked.
* **For the platform** - `platform_task(name, when, handler)`: once, in the platform
  organisation's context (for example the monthly price index every company reads).

When: `Every(minutes=...)` or `Daily(at="HH:MM")`, India time (the suite's business day).
A daily job that was missed (the server was off at that time) runs at the next check, also
when that is after midnight. A run by hand earlier in the day does not replace the daily one.
A daily job that failed is tried again an hour later, until it succeeds.
"""

from __future__ import annotations

import datetime as dt
import json
import traceback
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind
from app.platform.jobs.runner import JobEnvelope, JobOutcome, registered, run_job
from app.platform.organisations.public import active_buyer_ids, platform_org_id

IST = ZoneInfo("Asia/Kolkata")
PlatformTask = Callable[[Session, uuid.UUID], dict[str, Any] | None]
CompanyTask = Callable[[Session, uuid.UUID], None]
# Cron and the worker loop never wake at exactly the same second. Without this allowance a
# check a moment early would push an hourly job to the check after it, every time.
EARLY = dt.timedelta(seconds=30)
RETRY_FAILED_DAILY = dt.timedelta(hours=1)


@dataclass(frozen=True)
class Every:
    minutes: int

    def __post_init__(self) -> None:
        if self.minutes < 1:
            raise ValueError("a timed job runs at most once a minute")

    def due(self, last: dt.datetime | None, now: dt.datetime) -> bool:
        return last is None or now - last >= dt.timedelta(minutes=self.minutes) - EARLY

    def describe(self) -> str:
        return f"every {self.minutes} min"


@dataclass(frozen=True)
class Daily:
    at: str  # "HH:MM", India time

    def __post_init__(self) -> None:
        dt.time.fromisoformat(self.at)  # refuses a bad time at registration

    def due(self, last: dt.datetime | None, now: dt.datetime) -> bool:
        local = now.astimezone(IST)
        planned = dt.datetime.combine(local.date(), dt.time.fromisoformat(self.at), IST)
        if last is None:
            return local >= planned  # a new job waits for its first time
        if local < planned:
            planned -= dt.timedelta(days=1)  # the latest time it should have run
        return last < planned

    def describe(self) -> str:
        return f"daily at {self.at} IST"


When = Every | Daily


@dataclass(frozen=True)
class _Scheduled:
    name: str
    when: When
    kind: str  # "each_company" | "company_task" | "platform"
    task: PlatformTask | None = None
    company_task: CompanyTask | None = None


_SCHEDULED: dict[str, _Scheduled] = {}


def each_company(name: str, when: When) -> None:
    """Run the job registered as `name` (`@job(name, capability=...)`) for every active
    buying company, on this schedule."""
    if name in _SCHEDULED:
        raise ValueError(f"timed job {name!r} already scheduled")
    _SCHEDULED[name] = _Scheduled(name, when, "each_company")


def company_task(name: str, when: When, task: CompanyTask) -> None:
    """Run `task(db, org_id)` for every active buying company, in its own context (for a
    platform module, which has no licence to check)."""
    if name in _SCHEDULED:
        raise ValueError(f"timed job {name!r} already scheduled")
    _SCHEDULED[name] = _Scheduled(name, when, "company_task", company_task=task)


def platform_task(name: str, when: When, task: PlatformTask) -> None:
    """Run `task(db, platform_org_id)` once, in the platform organisation's context. It may
    return a small dict that is kept as the run's detail."""
    if name in _SCHEDULED:
        raise ValueError(f"timed job {name!r} already scheduled")
    _SCHEDULED[name] = _Scheduled(name, when, "platform", task)


def unschedule(name: str) -> None:
    _SCHEDULED.pop(name, None)


def scheduled() -> list[dict[str, str]]:
    """What is registered, for the status command and the documents."""
    return [
        {"name": s.name, "when": s.when.describe(), "kind": s.kind}
        for s in sorted(_SCHEDULED.values(), key=lambda s: s.name)
    ]


@dataclass
class RunReport:
    ran: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    not_due: list[str] = field(default_factory=list)
    busy: list[str] = field(default_factory=list)  # another scheduler is running it
    details: dict[str, Any] = field(default_factory=dict)


def _is_due(
    when: When, last: dt.datetime | None, last_status: str | None, now: dt.datetime
) -> bool:
    if when.due(last, now):
        return True
    # Otherwise one bad moment at 09:00 would cost the whole day's reminders.
    return (
        isinstance(when, Daily)
        and last_status == "failed"
        and last is not None
        and now - last >= RETRY_FAILED_DAILY - EARLY
    )


def _companies() -> list[uuid.UUID]:
    with tenant_session(org_id=None, org_kind=OrgKind.PLATFORM) as db:
        return active_buyer_ids(db)


def _platform_org() -> uuid.UUID | None:
    with tenant_session(org_id=None, org_kind=OrgKind.PLATFORM) as db:
        return platform_org_id(db)


def _run_each_company(name: str) -> tuple[bool, dict[str, Any]]:
    if not registered(name):
        return False, {"error": f"no job registered as {name!r}"}
    outcome = {"done": 0, "refused": 0, "failed": 0}
    errors: list[str] = []
    for org_id in _companies():
        try:
            result = run_job(JobEnvelope(name=name, org_id=org_id))
            outcome["done" if result is JobOutcome.DONE else "refused"] += 1
        except Exception as exc:
            outcome["failed"] += 1
            errors.append(f"{org_id}: {type(exc).__name__}: {exc}"[:300])
    detail: dict[str, Any] = dict(outcome)
    if errors:
        detail["errors"] = errors[:20]
    return not errors, detail


def _run_company_task(task: CompanyTask) -> tuple[bool, dict[str, Any]]:
    outcome: dict[str, Any] = {"done": 0, "failed": 0}
    errors: list[str] = []
    for org_id in _companies():
        try:
            with tenant_session(org_id=org_id, org_kind=OrgKind.BUYER) as db:
                task(db, org_id)
            outcome["done"] += 1
        except Exception as exc:
            outcome["failed"] += 1
            errors.append(f"{org_id}: {type(exc).__name__}: {exc}"[:300])
    if errors:
        outcome["errors"] = errors[:20]
    return not errors, outcome


def _run_platform(task: PlatformTask) -> tuple[bool, dict[str, Any]]:
    org_id = _platform_org()
    if org_id is None:
        return False, {"error": "no platform organisation (run bootstrap-platform)"}
    with tenant_session(org_id=org_id, org_kind=OrgKind.PLATFORM) as db:
        result = task(db, org_id) or {}
    ok = result.get("status") != "failed"
    return ok, result


def run_due(now: dt.datetime | None = None, *, only: str | None = None) -> RunReport:
    """Run every timed job that is due (or only `only`, due or not), once.

    Raises LookupError when `only` is not a timed job."""
    if only is not None and only not in _SCHEDULED:
        raise LookupError(f"no timed job named {only!r}")
    now = now or dt.datetime.now(dt.UTC)
    report = RunReport()
    for s in sorted(_SCHEDULED.values(), key=lambda s: s.name):
        if only is not None and s.name != only:
            continue
        with owner_engine().connect() as conn:
            conn.execute(
                text("INSERT INTO scheduled_runs (name) VALUES (:n) ON CONFLICT DO NOTHING"),
                {"n": s.name},
            )
            conn.commit()
            trans = conn.begin()
            row = conn.execute(
                text(
                    "SELECT last_started_at, last_status FROM scheduled_runs WHERE name = :n"
                    " FOR UPDATE SKIP LOCKED"
                ),
                {"n": s.name},
            ).first()
            if row is None:
                trans.rollback()
                report.busy.append(s.name)
                continue
            if only is None and not _is_due(s.when, row.last_started_at, row.last_status, now):
                trans.rollback()
                report.not_due.append(s.name)
                continue
            started = dt.datetime.now(dt.UTC)
            try:
                if s.kind == "platform":
                    assert s.task is not None
                    ok, detail = _run_platform(s.task)
                elif s.kind == "company_task":
                    assert s.company_task is not None
                    ok, detail = _run_company_task(s.company_task)
                else:
                    ok, detail = _run_each_company(s.name)
            except Exception as exc:
                ok = False
                detail = {
                    "error": f"{type(exc).__name__}: {exc}"[:500],
                    "where": traceback.format_exc(limit=3)[-800:],
                }
            conn.execute(
                text(
                    "UPDATE scheduled_runs SET last_started_at = :s, last_finished_at = now(),"
                    " last_status = :st, last_detail = CAST(:d AS jsonb), runs = runs + 1,"
                    " failures = failures + :f WHERE name = :n"
                ),
                {
                    "s": started,
                    "st": "ok" if ok else "failed",
                    "d": json.dumps(detail, default=str),
                    "f": 0 if ok else 1,
                    "n": s.name,
                },
            )
            trans.commit()
        (report.ran if ok else report.failed).append(s.name)
        report.details[s.name] = detail
    return report


def status() -> list[dict[str, Any]]:
    """Each registered timed job with its schedule and its last run."""
    with owner_engine().connect() as conn:
        rows = {r.name: r for r in conn.execute(text("SELECT * FROM scheduled_runs")).all()}
    out = []
    for s in scheduled():
        r = rows.get(s["name"])
        out.append(
            {
                **s,
                "last_started_at": r.last_started_at.isoformat()
                if r and r.last_started_at
                else None,
                "last_status": r.last_status if r else None,
                "runs": r.runs if r else 0,
                "failures": r.failures if r else 0,
                "last_detail": r.last_detail if r else None,
            }
        )
    return out
