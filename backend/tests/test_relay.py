"""The event relay delivers outbox events to consumers once, per tenant, per entitlement.

These tests are the proof that one module can react to another's event without importing
it, reading its tables or calling it (ADR-0010, ADR-0015).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.db import owner_engine, tenant_session
from app.core.events import publish
from app.platform.relay.public import Event, drain, on, run_once, unsubscribe
from tests.conftest import Org, World

SEEN: list[tuple[str, uuid.UUID, dict[str, Any]]] = []


def _publish(org: Org, event_type: str, version: int = 1, **payload: Any) -> int:
    with tenant_session(org_id=org.id, org_kind=org.kind) as db:
        return publish(
            db,
            org_id=org.id,
            module="refmod",
            event_type=event_type,
            version=version,
            payload=payload,
        )


def _delivery(outbox_id: int, consumer: str) -> Any:
    with owner_engine().connect() as conn:
        return conn.execute(
            text(
                "SELECT status, attempts, last_error FROM relay_deliveries"
                " WHERE outbox_id = :id AND consumer = :c"
            ),
            {"id": outbox_id, "c": consumer},
        ).one_or_none()


def _published(outbox_id: int) -> bool:
    with owner_engine().connect() as conn:
        return (
            conn.execute(
                text("SELECT published_at FROM outbox_events WHERE id = :id"), {"id": outbox_id}
            ).scalar_one()
            is not None
        )


@pytest.fixture
def event_type() -> str:
    return f"refmod.thing_happened.{uuid.uuid4().hex[:6]}"


@pytest.fixture(autouse=True)
def _clear(world: World) -> Iterator[None]:
    """Start from an empty outbox.

    Other modules' tests publish events and never run the relay, so by the time these run
    there can be a backlog of undelivered events older than the ones a test publishes
    itself. `run_once` takes the oldest batch, so without this a test's own event would
    sit behind that backlog and never be delivered. Draining first costs nothing — an
    event nobody consumes is released immediately — and keeps these tests independent of
    what the rest of the suite left behind.
    """
    drain()
    SEEN.clear()
    yield
    SEEN.clear()


@pytest.fixture
def consumer(event_type: str) -> Iterator[str]:
    name = "refdep"

    @on(event_type, version=1, consumer=name, capability="refmod.basic")
    def handler(db: Session, event: Event) -> None:
        SEEN.append((name, event.org_id, event.payload))

    yield name
    unsubscribe(event_type, 1, name)


def test_event_reaches_its_consumer_in_the_right_tenant(
    world: World, event_type: str, consumer: str
) -> None:
    a, b = world.org(), world.org()
    world.entitle(a, "refmod.basic")
    world.entitle(b, "refmod.basic")
    first = _publish(a, event_type, note="for a")
    second = _publish(b, event_type, note="for b")

    run_once()

    assert (consumer, a.id, {"note": "for a"}) in SEEN
    assert (consumer, b.id, {"note": "for b"}) in SEEN
    assert _delivery(first, consumer).status == "done"
    assert _published(first) and _published(second)


def test_handler_sees_only_its_own_organisation(world: World, event_type: str) -> None:
    """The proof that a consumer cannot read across tenants: it counts rows of a table
    that both organisations have written, and sees only its own."""
    counted: list[tuple[uuid.UUID, int]] = []

    @on(event_type, version=1, consumer="refdep", capability="refmod.basic")
    def handler(db: Session, event: Event) -> None:
        rows = db.execute(text("SELECT count(*) FROM ref_items")).scalar_one()
        counted.append((event.org_id, int(rows)))

    try:
        a, b = world.org(), world.org()
        world.entitle(a, "refmod.basic")
        world.entitle(b, "refmod.basic")
        headers = world.user(a, "refmod.write")
        for name in ("one", "two"):
            world.client.post("/api/v1/refmod/items", json={"name": name}, headers=headers)
        _publish(a, event_type)
        _publish(b, event_type)

        run_once()

        assert (a.id, 2) in counted and (b.id, 0) in counted
    finally:
        unsubscribe(event_type, 1, "refdep")


def test_delivered_once_however_often_the_relay_runs(
    world: World, event_type: str, consumer: str
) -> None:
    org = world.org()
    world.entitle(org, "refmod.basic")
    outbox_id = _publish(org, event_type)

    run_once()
    run_once()
    run_once()

    assert len(SEEN) == 1
    assert _delivery(outbox_id, consumer).attempts == 1


def test_consumer_without_the_capability_is_skipped_not_run(
    world: World, event_type: str, consumer: str
) -> None:
    org = world.org()  # active, but never entitled to refmod.basic
    outbox_id = _publish(org, event_type)

    run_once()

    assert SEEN == []
    assert _delivery(outbox_id, consumer).status == "skipped"
    assert _published(outbox_id), "a skipped consumer must not hold the event for ever"


def test_event_nobody_consumes_is_published_at_once(world: World) -> None:
    org = world.org()
    outbox_id = _publish(org, f"refmod.unheard.{uuid.uuid4().hex[:6]}")

    run_once()

    assert _published(outbox_id)


def test_failing_handler_is_retried_then_given_up_on_and_audited(
    world: World, event_type: str
) -> None:
    attempts: list[int] = []

    @on(event_type, version=1, consumer="refdep", capability="refmod.basic")
    def handler(db: Session, event: Event) -> None:
        attempts.append(1)
        raise RuntimeError("consumer is broken")

    try:
        org = world.org()
        world.entitle(org, "refmod.basic")
        outbox_id = _publish(org, event_type)

        for _ in range(2):
            run_once()
        row = _delivery(outbox_id, "refdep")
        assert row.status == "pending" and row.attempts == 2
        assert "consumer is broken" in row.last_error
        assert not _published(outbox_id), "an undelivered event must not be marked published"

        run_once()  # third attempt reaches max_attempts=3 below
        for _ in range(3):
            run_once(max_attempts=3)

        row = _delivery(outbox_id, "refdep")
        assert row.status == "failed"
        assert len(attempts) == row.attempts
        with owner_engine().connect() as conn:
            action = conn.execute(
                text("SELECT action FROM audit_events WHERE org_id = :o AND subject_id = :s"),
                {"o": org.id, "s": str(outbox_id)},
            ).scalar_one()
        assert action == "relay.delivery_failed"
        assert _published(outbox_id), "giving up must not block the queue"
    finally:
        unsubscribe(event_type, 1, "refdep")


def test_one_broken_consumer_does_not_stop_another(world: World, event_type: str) -> None:
    @on(event_type, version=1, consumer="refdep", capability="refmod.basic")
    def broken(db: Session, event: Event) -> None:
        raise RuntimeError("no")

    @on(event_type, version=1, consumer="refmod", capability="refmod.basic")
    def working(db: Session, event: Event) -> None:
        SEEN.append(("refmod", event.org_id, event.payload))

    try:
        org = world.org()
        world.entitle(org, "refmod.basic")
        outbox_id = _publish(org, event_type, n=1)

        report = run_once()

        assert ("refmod", org.id, {"n": 1}) in SEEN
        assert _delivery(outbox_id, "refmod").status == "done"
        assert _delivery(outbox_id, "refdep").status == "pending"
        assert not _published(outbox_id), "one consumer still owes delivery"
        assert report.delivered == 1 and report.failed == 1
    finally:
        unsubscribe(event_type, 1, "refdep")
        unsubscribe(event_type, 1, "refmod")


def test_version_is_part_of_the_subscription(world: World, event_type: str, consumer: str) -> None:
    org = world.org()
    world.entitle(org, "refmod.basic")
    outbox_id = _publish(org, event_type, version=2)

    run_once()

    assert SEEN == [], "a v1 consumer must not be given a v2 event"
    assert _delivery(outbox_id, consumer) is None
    assert _published(outbox_id)


def test_two_consumers_cannot_share_a_name(event_type: str, consumer: str) -> None:
    with pytest.raises(ValueError):

        @on(event_type, version=1, consumer=consumer)
        def second(db: Session, event: Event) -> None: ...


def test_drain_empties_the_backlog(world: World, event_type: str, consumer: str) -> None:
    org = world.org()
    world.entitle(org, "refmod.basic")
    ids = [_publish(org, event_type, n=i) for i in range(5)]

    report = drain(limit=2)

    assert len(SEEN) == 5
    assert all(_published(i) for i in ids)
    assert report.delivered == 5


def test_delivery_rows_are_not_visible_across_tenants(
    world: World, event_type: str, consumer: str
) -> None:
    a, b = world.org(), world.org()
    world.entitle(a, "refmod.basic")
    outbox_id = _publish(a, event_type)
    run_once()

    with tenant_session(org_id=b.id, org_kind=b.kind) as db:
        seen = db.execute(
            text("SELECT count(*) FROM relay_deliveries WHERE outbox_id = :id"), {"id": outbox_id}
        ).scalar_one()
    assert seen == 0
