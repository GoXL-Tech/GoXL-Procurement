# ADR-0018: How a vendor's action reaches the buying company's event stream

**Status:** Accepted — engineering decision, 7 Dec 2026. Extends ADR-0010 §8
(transactional outbox, idempotent consumers) and the multi-tenant rules of ADR-0003 and
ADR-0013. Closes the platform gap recorded in `quotations.md` and `purchase-orders.md`.

## Context

A vendor is its own tenant. Everything about a vendor acting on a buying company's record
is therefore cross-tenant, and the pattern for the *data* was settled when `vendors` and
`vendor_portal` were built: a module publishes a `SECURITY DEFINER` function that refuses
any session whose `app.org_kind` is not `vendor`, narrows on `app_current_org()` itself,
and writes into the buyer's tables. `quotation_submit` and `purchase_order_acknowledge`
work that way.

The *event* had no such path. `app.core.events.publish` runs as the application role, and
the outbox's INSERT policy accepts only a row whose `org_id` is the writing session's own,
which is exactly right for every ordinary publish and exactly wrong here. So two facts
reached a buyer's tables and never its event stream:

- a vendor submits a quotation — `quotations.quote_submitted` was documented as a gap;
- a vendor acknowledges a purchase order — BR-402's second half, *the buyer is notified*,
  could not be built at all.

Both were left undone rather than improvised, because the obvious fix is dangerous. A
function that let the application role name an organisation, an event type and a payload
would let a vendor's own request forge `workflow.approval_decided` into a buying company's
stream, and that event settles approvals.

## Decision

1. **One function, in core:** `outbox_publish_on_behalf(p_org, p_module, p_event_type,
   p_version, p_payload)`, `SECURITY DEFINER`, core migration 0003.
2. **The guard is the missing grant.** `EXECUTE` is revoked from `PUBLIC` and **not
   granted to `goxl_app`**. Because `EXECUTE` is checked against the *definer* of the
   calling function, it is reachable only from inside another `SECURITY DEFINER` function
   owned by the same role — one written in a migration and reviewed. A vendor's request
   runs as `goxl_app` and is refused outright, so a vendor can cause exactly the events a
   module's own vendor-side function chooses to write, with a payload that function builds
   from the row it has just written, and nothing else.
3. **A module may not borrow another's name.** The event type must be `<module>.<name>`
   and the module part must equal `p_module`. The forgery that matters is refused even
   from a definer function that tried it.
4. **The notice is written on the buyer's side, not the vendor's.** The cross-tenant step
   is the event and only the event. The relay delivers it in the owning company's tenant
   context, where the consuming module calls `notifications.public.notify` in the ordinary
   way. No vendor session touches a buyer's notifications table, and
   `notifications.public.notify` keeps its rule that `org_id` is the session's own company.
5. **Nothing else changes.** Every same-tenant publish stays on
   `app.core.events.publish`. This is for the one case that cannot use it.

## Consequences

- `quotations.quote_submitted` is published from `quotation_submit` (migration `quo_0002`).
  Its payload carries the RFQ, the quotation and the vendor, and **no commercial terms**:
  BR-304 seals a quotation until the deadline and a consumer knows nothing about
  deadlines.
- `purchase_orders.po_acknowledged` is published from `purchase_order_acknowledge`
  (migration `po_0002`), inside the same `UPDATE ... RETURNING` guard as the status
  change, so an acknowledgement that changed nothing publishes nothing. The module's own
  relay handler writes BR-402's notice.
- BR-402 says the buyer is notified but names no person. The notice goes to whoever
  awarded the order, which the PO record already names; an inactive user is skipped. If
  the founder wants the procurement group, it is a one-line change.
- Nothing consumes `quotations.quote_submitted` yet. Who should be told that a quote has
  arrived, and whether the vendor may be named before the deadline, is **O-8** in the
  ownership register — a founder's call, not a coding one.
- `p_org` is not checked against `organisations`: core sits below that module and its
  migration branch, and `outbox_events.org_id` carries no foreign key for the same reason.
  An event addressed to an organisation that is not there is dead-lettered by the relay
  with an audit entry.
- `backend/tests/test_outbox_on_behalf.py` holds the guard: the application role cannot
  call the function for anybody, not even for itself, and a module cannot name another
  module's event. If those tests ever fail, a vendor session can forge events.
