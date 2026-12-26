"""The scheduler: timed jobs run by themselves, once per due time, for every active company
(in its own context and only with the capability) or once for the platform; failures are
recorded and never stop the other jobs or companies; two schedulers never run a job twice."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.db import owner_engine
from app.core.principal import OrgKind
from app.platform.jobs.public import (
    Daily,
    Every,
    company_task,
    each_company,
    job,
    platform_task,
    run_due,
    status,
    unregister,
    unschedule,
)
from tests.conftest import World

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
SEEN: list[uuid.UUID] = []


def _at(day: int, hh: int, mm: int = 0) -> dt.datetime:
    return dt.datetime(2026, 12, day, hh, mm, tzinfo=IST)


def test_when_a_timed_job_is_due() -> None:
    daily = Daily(at="06:30")
    assert daily.due(None, _at(26, 7)) is True
    assert daily.due(None, _at(26, 6, 29)) is False  # not yet today
    assert daily.due(_at(26, 6, 31), _at(26, 23)) is False  # already ran today
    assert daily.due(_at(25, 6, 31), _at(26, 6, 30)) is True
    assert daily.due(_at(24, 6, 31), _at(26, 10)) is True  # missed days: runs once now
    every = Every(minutes=60)
    assert every.due(_at(26, 7), _at(26, 7, 59)) is False
    assert every.due(_at(26, 7), _at(26, 8)) is True
    with pytest.raises(ValueError):
        Daily(at="25:00")
    with pytest.raises(ValueError):
        Every(minutes=0)


@pytest.fixture
def company_job(world: World) -> Iterator[str]:
    name = f"refmod.sched.{uuid.uuid4().hex[:6]}"

    @job(name, capability="refmod.basic")
    def handler(db: Session, org_id: uuid.UUID, payload: dict[str, Any]) -> None:
        db.execute(text("SELECT count(*) FROM ref_items")).scalar_one()  # its own context
        SEEN.append(org_id)

    each_company(name, Every(minutes=60))
    yield name
    unschedule(name)
    unregister(name)


def _row(name: str) -> dict[str, Any]:
    return next(s for s in status() if s["name"] == name)


def test_a_company_job_runs_for_every_company_that_has_the_capability(
    world: World, company_job: str
) -> None:
    with_cap, without = world.org(), world.org()
    world.entitle(with_cap, "refmod.basic")
    now = dt.datetime.now(dt.UTC)
    report = run_due(now)
    assert company_job in report.ran
    assert with_cap.id in SEEN and without.id not in SEEN
    detail = report.details[company_job]
    assert detail["done"] >= 1 and detail["refused"] >= 1 and detail["failed"] == 0

    SEEN.clear()
    again = run_due(now + dt.timedelta(minutes=10))
    assert company_job in again.not_due and SEEN == []  # not due for another 50 minutes
    assert company_job in run_due(now + dt.timedelta(minutes=61)).ran
    assert _row(company_job)["runs"] == 2 and _row(company_job)["last_status"] == "ok"


def test_one_companys_failure_is_recorded_and_the_others_still_run(world: World) -> None:
    name = f"refmod.flaky.{uuid.uuid4().hex[:6]}"
    bad, good = world.org(), world.org()
    for org in (bad, good):
        world.entitle(org, "refmod.basic")
    reached: list[uuid.UUID] = []

    @job(name, capability="refmod.basic")
    def handler(db: Session, org_id: uuid.UUID, payload: dict[str, Any]) -> None:
        if org_id == bad.id:
            raise RuntimeError("broken data")
        reached.append(org_id)

    each_company(name, Every(minutes=5))
    try:
        report = run_due(only=name)
        assert name in report.failed and good.id in reached
        assert any("broken data" in e for e in report.details[name]["errors"])
        assert _row(name)["failures"] == 1
    finally:
        unschedule(name)
        unregister(name)


def test_a_platform_task_runs_once_in_the_platform_context(world: World) -> None:
    world.org(OrgKind.PLATFORM)  # the platform organisation exists
    calls: list[str] = []

    def task(db: Session, org_id: uuid.UUID) -> dict[str, Any]:
        kind = db.scalar(text("SELECT current_setting('app.org_kind', true)"))
        calls.append(str(kind))
        return {"status": "failed", "reason": "source unreachable"} if len(calls) > 1 else {}

    name = f"test.platform.{uuid.uuid4().hex[:6]}"
    platform_task(name, Daily(at="00:00"), task)
    try:
        assert name in run_due(only=name).ran
        assert calls == ["platform"]
        failed = run_due(only=name)  # forced again: this time the task reports a failure
        assert name in failed.failed and _row(name)["last_detail"]["reason"] == "source unreachable"
    finally:
        unschedule(name)


def test_two_schedulers_never_run_the_same_job_at_once(world: World, company_job: str) -> None:
    with owner_engine().connect() as conn:
        conn.execute(
            text("INSERT INTO scheduled_runs (name) VALUES (:n) ON CONFLICT DO NOTHING"),
            {"n": company_job},
        )
        conn.commit()
        conn.begin()
        conn.execute(
            text("SELECT 1 FROM scheduled_runs WHERE name = :n FOR UPDATE"), {"n": company_job}
        )
        report = run_due(only=company_job)  # the other scheduler holds it
        assert company_job in report.busy and company_job not in report.ran
        conn.rollback()


def test_the_market_rates_download_is_scheduled_daily() -> None:
    import app.modules.market_rates.jobs  # noqa: F401 - registers on import

    row = _row("market_rates.wpi_download")
    assert (row["when"], row["kind"]) == ("daily at 06:30 IST", "platform")


def test_a_platform_module_runs_a_task_in_every_companys_own_context(world: World) -> None:
    a, b = world.org(), world.org()
    seen: dict[uuid.UUID, str] = {}

    def task(db: Session, org_id: uuid.UUID) -> None:
        seen[org_id] = str(db.scalar(text("SELECT current_setting('app.org_id', true)")))

    name = f"test.company.{uuid.uuid4().hex[:6]}"
    company_task(name, Daily(at="00:00"), task)
    try:
        assert name in run_due(only=name).ran
        assert seen[a.id] == str(a.id) and seen[b.id] == str(b.id)
    finally:
        unschedule(name)
