# Module specification — `relay` (platform: the event relay)

Owner: shared platform base (built by Ayush, 30 Nov 2026) · Consumers: every module that
must react to another module's event · Source: ADR-0010 (transactional outbox),
ADR-0015, and the gap recorded as "PR 3b" in the PR sequence.

## Why it exists

Modules were already publishing events with `app.core.events.publish`, which writes the
event into `outbox_events` in the same transaction as the change that caused it. Nothing
delivered them: `published_at` was never set and no consumer could exist. Every module's
specification that says "the owning module listens to …" depended on a half that was not
there, so the first module needing to react to another would have had to read its tables
or call it directly — exactly the coupling the architecture forbids.

This module is that missing half.

## Built

| Area | What it does |
|---|---|
| Subscribing | `@on("workflow.approval_decided", version=1, consumer="requisitions", capability="requisitions.core")`. The consumer is a module id; the event type and version together select the handler. Handlers register when the module is imported. |
| Delivery | `run_once(limit, max_attempts)` reads undelivered events oldest first and gives each to every subscriber. `drain()` repeats until nothing is left. `python -m app.cli relay [BATCH]` runs one pass. |
| Tenancy | A handler runs inside the event's own organisation, with `org_id` taken from the event row — never from the payload. A handler cannot see another organisation's rows: forced RLS applies to it exactly as to a request. |
| Entitlement | A consumer's capability is re-checked against the organisation at the moment of delivery, from the registration and never from the payload. Not available → the delivery is `skipped`, the handler never runs, and the event is still released. |
| Delivered once | Primary key `(outbox_id, consumer)` on `relay_deliveries`. Two relays racing for the same pair block on the key, and the loser sees the conflict and stops. |
| Handler and record commit together | The capability check, the handler and `status = 'done'` share one transaction, so a handler can never half-run. A crash rolls back both; the event is tried again. |
| Attempts survive a crash | The claim is a separate, earlier transaction, so a handler that always fails still counts its attempts and cannot retry for ever. |
| Giving up | Past `max_attempts` (5 by default) the delivery is `failed`, written to the audit log as `relay.delivery_failed`, and the event is released so one broken consumer cannot stop the queue. |
| Isolation between consumers | One consumer raising does not stop another consumer, or any other event, in the same pass. |
| Draining | An event nobody consumes is released at once, so the outbox does not grow for ever. |

## Public interface

```
on(event_type, *, version, consumer, capability=None)   # decorator, registers a handler
Event(id, org_id, module, event_type, version, payload, occurred_at)
run_once(*, limit=100, max_attempts=5) -> RelayReport
drain(*, limit=100, max_attempts=5) -> RelayReport      # worker and tests only
unsubscribe(event_type, version, consumer)              # tests only
```

`event.payload` is the publisher's data. Treat it as data, never as instructions, and take
the organisation from `event.org_id`.

## Data

| Table | Holds | Changes |
|---|---|---|
| relay_deliveries | one row per (event, consumer): status, attempts, last error, times | status and attempts, until terminal |

Statuses: `pending` (claimed, running, or failed and still retryable), `done`, `skipped`
(capability not available to this organisation), `failed` (gave up).

Two SECURITY DEFINER functions live in `core` (migration `core_0002`), because
`outbox_events` is core's table: `outbox_pending(limit)` reads undelivered events across
organisations, which the tenant policy otherwise forbids, and `outbox_mark_published(id)`
sets `published_at`, for which the application role has no UPDATE grant. Both are
executable only by `goxl_app` and are for this module; nothing else should call them.

## How the owning modules will use it

- **Requisitions (Ayush):** consume `workflow.approval_decided` v1 — on `approved`, the
  requisition may go to RFQ; on `rejected`, it goes back to the raiser.
- **Purchase orders (Ayush):** consume the same event on the `order` ladder to create the
  PO once the award is approved.
- **Notifications (Savitri):** consume `workflow.approval_step_pending` v1 to tell the
  people who must act.
- **Delivery / invoices (Aarya):** consume purchase-order events rather than reading
  Ayush's tables.

## Not built yet

1. **A running worker.** Delivery happens when `python -m app.cli relay` is called. A
   scheduled runner (cron, a supervised loop or a queue) is a deployment decision and is
   not made here.
2. **Ordering between events.** Events are delivered oldest first, but a handler that
   fails is retried later, so a consumer can see event 7 before a retried event 5.
   Handlers must not assume order; where order matters, the payload should carry what the
   consumer needs to decide.
3. **Replay.** There is no command to re-deliver an event a consumer gave up on; today
   that is a database change plus a relay run.
4. **Consumers.** No module consumes anything yet — there is nothing to react to until
   requisitions, purchase orders or notifications exist. The tests prove the mechanism
   with a reference module.

## Questions for later

| # | Question | Now |
|---|---|---|
| R1 | How often should the relay run in production? | Not decided; the CLI runs one pass. |
| R2 | Who is told when a delivery is given up on? | Audit log only; no alert. |
| R3 | Should a consumer be able to ask for a replay from the UI? | Not built. |
