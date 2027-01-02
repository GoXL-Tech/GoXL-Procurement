"""Upcoming events: what needs a reminder right now (Notification Center, first tab).

The Notification Center does not know anything about bills, RFQs or stock. Each owning
module registers an **event source** that looks at its own data and returns the reminders
it wants; this module only collects them, applies the company's Phase 2 rules, sorts them
and shows them.

    from app.platform.notifications.public import ReminderEvent, Recipient, register_source

    def my_source(db, ctx):            # ctx carries today's date and the lead times
        return [ReminderEvent(kind="bill_due", key="bd:BILL-1", ...)]

    register_source("payables", ("bill_due", "bill_overdue"), my_source)

An event type whose owning module has not registered a source simply returns nothing;
`summary()` lists those in `event_types_without_a_source`. All eleven event types are
supported here and are covered by the tests.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.core.principal import Principal, SystemPrincipal
from app.platform.notifications import rules
from app.platform.notifications.clock import business_day

PRIORITIES = ("high", "medium", "low")
PRIORITY_ORDER = {p: i for i, p in enumerate(PRIORITIES)}
RECIPIENT_KINDS = ("user", "role", "vendor")


@dataclass(frozen=True, slots=True)
class Recipient:
    """Who must see the reminder.

    * `user` — one person of this company, by user id; reaches the in-app inbox.
    * `role` — everybody of this company holding that role (e.g. `accounts`); resolved to
      people through `access.public.role_holders`.
    * `vendor` — a vendor organisation this company works with. In-app, it goes to the
      vendor's own team in the vendor's own inbox (`vendor_inbox`), so the message must
      hold nothing the vendor may not read.
    """

    kind: str
    id: str
    name: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in RECIPIENT_KINDS:
            raise ValueError(f"recipient kind must be one of {', '.join(RECIPIENT_KINDS)}")


@dataclass(frozen=True, slots=True)
class ReminderEvent:
    """One thing that needs a reminder, as the owning module describes it."""

    kind: str
    key: str  # stable for the same thing on the same day, so it is not sent twice
    title: str
    message: str
    recipients: tuple[Recipient, ...]
    priority: str = "medium"
    due_date: dt.date | None = None
    project: str | None = None
    reference: str | None = None
    channels: tuple[str, ...] = ("inapp",)  # what the module suggests
    link_path: str | None = None  # the record it is about, for the people of this company
    vendor_link_path: str | None = None  # the same record in the vendor's own portal

    def __post_init__(self) -> None:
        if self.kind not in rules.EVENTS:
            raise ValueError(f"unknown reminder event {self.kind!r}")
        if self.priority not in PRIORITIES:
            raise ValueError(f"priority must be one of {', '.join(PRIORITIES)}")
        unknown = sorted(set(self.channels) - set(rules.CHANNELS))
        if unknown:
            raise ValueError(f"unknown channel: {', '.join(unknown)}")


@dataclass(frozen=True, slots=True)
class ScanContext:
    """What a source needs to decide what is due: today, and the company's lead times.

    `today` is the day in the business timezone (Asia/Kolkata), never the server's day.
    """

    org_id: uuid.UUID
    today: dt.date
    lead_days: dict[str, int]
    kinds: frozenset[str]  # only these event types are wanted


Source = Callable[[Session, ScanContext], Sequence[ReminderEvent]]


@dataclass(frozen=True, slots=True)
class _Registered:
    module: str
    kinds: frozenset[str]
    source: Source


_sources: dict[str, _Registered] = {}


def register_source(module: str, kinds: Sequence[str], source: Source) -> None:
    """Called once by the owning module (at import time) to offer its reminders."""
    unknown = sorted(set(kinds) - set(rules.EVENTS))
    if unknown:
        raise ValueError(f"unknown reminder event: {', '.join(unknown)}")
    _sources[module] = _Registered(module, frozenset(kinds), source)


def unregister_source(module: str) -> None:
    _sources.pop(module, None)


def registered_kinds() -> dict[str, str]:
    """event type -> the module that supplies it. Event types with no module are missing."""
    return {kind: reg.module for reg in _sources.values() for kind in reg.kinds}


# -- collecting -------------------------------------------------------------------------


def _allowed_channels(suggested: Sequence[str], enabled: dict[str, bool]) -> tuple[str, ...]:
    """What the module suggests, kept to what the company switched on.

    If the company has switched off every channel the module suggested, the reminder still
    goes to the in-app inbox, which is private and always available (as in the prototype).
    """
    allowed = tuple(c for c in suggested if enabled.get(c))
    return allowed or ("inapp",)


def _view(event: ReminderEvent, channels: tuple[str, ...]) -> dict[str, Any]:
    return {
        "kind": event.kind,
        "label": rules.EVENTS[event.kind],
        "key": event.key,
        "title": event.title,
        "message": event.message,
        "recipients": [{"kind": r.kind, "id": r.id, "name": r.name} for r in event.recipients],
        "priority": event.priority,
        "due_date": event.due_date,
        "project": event.project,
        "reference": event.reference,
        "channels": list(channels),
        "link_path": event.link_path,
    }


def collect(
    db: Session,
    principal: Principal | SystemPrincipal,
    *,
    kinds: Sequence[str] | None = None,
    modules: Collection[str] | None = None,
) -> list[tuple[ReminderEvent, tuple[str, ...]]]:
    """Every event that needs a reminder now, with the channels the company allows.

    Event types the company switched off in its rules are left out. With `modules`, only
    those modules are asked; a source named `payables.gst` belongs to `payables`.
    """
    live = rules.effective(db, principal.org_id)
    wanted = {k for k, on in live["events"].items() if on}
    if kinds is not None:
        wanted &= set(kinds)
    context = ScanContext(
        org_id=principal.org_id,
        today=business_day(),
        lead_days=dict(live["lead_days"]),
        kinds=frozenset(wanted),
    )
    out: list[tuple[ReminderEvent, tuple[str, ...]]] = []
    for reg in sorted(_sources.values(), key=lambda r: r.module):
        if not reg.kinds & wanted:
            continue
        if modules is not None and reg.module.split(".")[0] not in modules:
            continue
        for event in reg.source(db, context):
            if event.kind not in wanted:
                continue  # a source must not answer for an event the company switched off
            out.append((event, _allowed_channels(event.channels, live["channels"])))
    out.sort(
        key=lambda pair: (
            PRIORITY_ORDER[pair[0].priority],
            pair[0].due_date or dt.date.max,
            pair[0].key,
        )
    )
    return out


def upcoming(
    db: Session, principal: Principal, *, kinds: Sequence[str] | None = None
) -> list[dict[str, Any]]:
    """The Upcoming Events list: highest priority first, then the earliest due date."""
    return [_view(event, channels) for event, channels in collect(db, principal, kinds=kinds)]


def summary(db: Session, principal: Principal) -> dict[str, Any]:
    """Counts for the tiles at the top of the screen."""
    events = collect(db, principal)
    by_kind: dict[str, int] = {}
    by_priority = dict.fromkeys(PRIORITIES, 0)
    for event, _ in events:
        by_kind[event.kind] = by_kind.get(event.kind, 0) + 1
        by_priority[event.priority] += 1
    missing = sorted(set(rules.EVENTS) - set(registered_kinds()))
    return {
        "total": len(events),
        "by_kind": by_kind,
        "by_priority": by_priority,
        # Event types no module supplies yet: nothing can be found for them.
        "event_types_without_a_source": missing,
    }
