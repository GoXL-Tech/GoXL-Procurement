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

from app import cli
from app.core.db import owner_engine
from app.core.principal import OrgKind
from app.core.registry_state import get_registry, set_registry
from app.platform.jobs.public import (
    Daily,
    Every,
    RunReport,
    company_task,
    each_company,
    job,
    platform_task,
    run_due,
    status,
    unregister,
    unschedule,
)
from app.platform.notifications import ports
from app.platform.relay.service import RelayReport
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
    assert every.due(_at(26, 7), _at(26, 8) - dt.timedelta(seconds=5)) is True  # no drift
    with pytest.raises(ValueError):
        Daily(at="25:00")
    with pytest.raises(ValueError):
        Every(minutes=0)


def test_a_missed_late_job_runs_after_midnight_and_only_once() -> None:
    late = Daily(at="23:50")
    assert late.due(_at(24, 23, 51), _at(26, 0, 10)) is True  # the 25th was missed
    assert late.due(_at(26, 0, 10), _at(26, 0, 15)) is False
    assert late.due(_at(26, 0, 10), _at(26, 23, 50)) is True


def test_a_run_by_hand_does_not_replace_the_daily_run() -> None:
    assert Daily(at="06:30").due(_at(26, 1), _at(26, 6, 30)) is True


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


def test_a_failed_daily_job_is_tried_again_after_an_hour(world: World) -> None:
    world.org(OrgKind.PLATFORM)
    results = [{"status": "failed"}, {"status": "ok"}]
    name = f"test.retry.{uuid.uuid4().hex[:6]}"
    platform_task(name, Daily(at="00:00"), lambda db, org_id: results.pop(0))
    try:
        assert name in run_due(only=name).failed
        started = dt.datetime.fromisoformat(_row(name)["last_started_at"])
        with owner_engine().begin() as conn:  # keep the clock clear of midnight
            noon = started.astimezone(IST).replace(hour=12, minute=0)
            conn.execute(
                text("UPDATE scheduled_runs SET last_started_at = :t WHERE name = :n"),
                {"t": noon, "n": name},
            )
        assert name in run_due(noon + dt.timedelta(minutes=10)).not_due
        assert name in run_due(noon + dt.timedelta(minutes=60)).ran
    finally:
        unschedule(name)


@pytest.fixture
def own_process() -> Iterator[None]:
    """The commands build and set their own registry, as in a fresh process."""
    before = get_registry()
    yield
    cli.wire_modules(before)
    set_registry(before)


def test_a_wrong_job_name_is_refused(
    world: World, own_process: None, capsys: pytest.CaptureFixture[str]
) -> None:
    for argv in (
        ["--job", "no.such.job"],
        ["--job"],
        ["--job", "market_rates.wpi_download", "--loop"],
    ):
        assert cli.main(["run-scheduler", *argv]) == 2
    assert "market_rates.wpi_download" in capsys.readouterr().err
    with pytest.raises(LookupError):
        run_due(only="no.such.job")


def test_the_worker_keeps_going_after_an_error(
    world: World, own_process: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    checks: list[int] = []

    class Stop(BaseException):
        pass

    def check(**_: Any) -> RunReport:
        checks.append(1)
        if len(checks) == 1:
            raise ConnectionError("database restarting")
        raise Stop

    monkeypatch.setattr("app.platform.jobs.public.run_due", check)
    monkeypatch.setattr("time.sleep", lambda _: None)
    with pytest.raises(Stop):
        cli.main(["run-scheduler", "--loop"])
    assert len(checks) == 2


def test_the_relay_command_joins_the_modules(
    world: World, own_process: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without this, a vendor invited to a negotiation is never told: the handler cannot
    prove the invitation and skips it."""
    ports.unregister_vendor_round_reader()
    joined: list[bool] = []

    def deliver(**_: Any) -> RelayReport:
        joined.append(ports.vendor_round_reader_available())
        return RelayReport()

    monkeypatch.setattr("app.platform.relay.public.run_once", deliver)
    assert cli.main(["relay"]) == 0
    assert joined == [True]
