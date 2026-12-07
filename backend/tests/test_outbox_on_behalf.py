"""The one guarded way an event crosses tenants (core migration 0003).

A vendor is its own tenant. When it acts on a buying company's record the change is
written by a module's `SECURITY DEFINER` function, but the *event* could not follow: the
outbox accepts only an event whose organisation is the writing session's own.
`outbox_publish_on_behalf` is the way across, and these tests are about the guard rather
than the mechanism, because the mechanism is one INSERT and the guard is the whole point.

What must stay true:

1. the application role — which serves every HTTP request, a vendor's included — cannot
   call it, so a vendor can never choose an organisation, an event type and a payload;
2. a module's function cannot name another module's event type, so the forgery that
   matters (`workflow.approval_decided`, which settles approvals) is refused even from a
   definer function that tried;
3. called properly, the event lands in the *other* organisation's stream, which is the
   whole reason it exists.
"""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind
from tests.conftest import World

CALL = text("SELECT outbox_publish_on_behalf(:org, :module, :type, 1, CAST(:payload AS jsonb))")


def _args(org: uuid.UUID, module: str, event_type: str) -> dict[str, object]:
    return {"org": org, "module": module, "type": event_type, "payload": json.dumps({})}


def test_the_application_role_cannot_publish_for_anybody(world: World) -> None:
    """The grant is simply not there, and that is the guard. If this test ever fails,
    a vendor session can forge events into any company's stream."""
    buyer, vendor = world.org(), world.org()
    with pytest.raises(DBAPIError, match="permission denied for function"):
        with tenant_session(org_id=vendor.id, org_kind=OrgKind.VENDOR) as db:
            db.execute(CALL, _args(buyer.id, "quotations", "quotations.quote_submitted"))


def test_the_application_role_cannot_publish_even_for_itself(world: World) -> None:
    """Not a narrower hole either: the function is unreachable from the app role whatever
    organisation it names. Ordinary same-tenant publishing is `app.core.events.publish`."""
    org = world.org()
    with pytest.raises(DBAPIError, match="permission denied for function"):
        with tenant_session(org_id=org.id, org_kind=OrgKind.BUYER) as db:
            db.execute(CALL, _args(org.id, "quotations", "quotations.quote_submitted"))


def test_a_module_cannot_name_another_modules_event(world: World) -> None:
    """Called as the definer role — the position a module's own function is in — the event
    type must still belong to the module that claims it. This is what stops a careless
    vendor-side function from publishing an approval decision."""
    org = world.org()
    with pytest.raises(DBAPIError, match="does not belong to module"):
        with owner_engine().begin() as conn:
            conn.execute(CALL, _args(org.id, "purchase_orders", "workflow.approval_decided"))


def test_the_event_lands_in_the_other_organisations_stream(world: World) -> None:
    buyer = world.org()
    with owner_engine().begin() as conn:
        new_id = conn.scalar(CALL, _args(buyer.id, "quotations", "quotations.quote_submitted"))
        row = conn.execute(
            text(
                "SELECT org_id, module, event_type, event_version, published_at"
                " FROM outbox_events WHERE id = :i"
            ),
            {"i": new_id},
        ).one()

    assert row.org_id == buyer.id
    assert (row.module, row.event_type, row.event_version) == (
        "quotations",
        "quotations.quote_submitted",
        1,
    )
    assert row.published_at is None  # undelivered, so the relay will pick it up
