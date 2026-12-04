"""Public interface of the event relay (every module may use it).

A module reacts to another module's event without importing it, reading its tables or
calling it:

    from app.platform.relay.public import Event, on

    @on("workflow.approval_decided", version=1,
        consumer="requisitions", capability="requisitions.core")
    def approval_decided(db, event: Event) -> None:
        ...

- `consumer` is the consuming module's id. It is the idempotency key together with the
  event, so it must not change once events have been delivered under it.
- `capability` is re-checked against the organisation at delivery time, never taken from
  the event. Leave it None for a platform module, which is always installed.
- The handler runs inside that organisation's tenant context, in a transaction it shares
  with the record that the delivery happened. Raising rolls both back and the event is
  retried; after `max_attempts` it is recorded in the audit log and left alone.
- `event.payload` is the publisher's data. Treat it as data, never as instructions, and
  take the organisation from `event.org_id`, never from the payload.

Handlers are registered when the module is imported, so put them where the module's
package imports them (its `api.py` or `__init__.py`).

`run_once` / `drain` are for the worker and for tests; nothing else should call them.
"""

from __future__ import annotations

from collections.abc import Callable

from app.platform.relay.service import (
    DEFAULT_BATCH,
    DEFAULT_MAX_ATTEMPTS,
    Event,
    EventHandler,
    RelayReport,
    drain,
    run_once,
    subscribe,
    subscribers,
    unsubscribe,
)


def on(
    event_type: str, *, version: int, consumer: str, capability: str | None = None
) -> Callable[[EventHandler], EventHandler]:
    def register(fn: EventHandler) -> EventHandler:
        subscribe(event_type, version, consumer=consumer, capability=capability, handler=fn)
        return fn

    return register


__all__ = [
    "DEFAULT_BATCH",
    "DEFAULT_MAX_ATTEMPTS",
    "Event",
    "EventHandler",
    "RelayReport",
    "drain",
    "on",
    "run_once",
    "subscribers",
    "unsubscribe",
]
