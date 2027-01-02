# Purchase orders (Y11)

Ayush's half of screen 18, *POs, Delivery and Invoices*. Aarya's half — delivery, goods
receipt, invoices and the three-way match — reads what this module writes (contract X5).

The founder's rule is the whole shape of this module: **final award approval generates the
purchase order automatically** (BR-401, JM p.29). Nobody types a purchase order. There is
no "create PO" endpoint, and there is no screen on which a rate or a quantity is entered,
because every commercial figure already exists on the quotation the `order` ladder
approved. A person entering them again is a chance to differ from what was approved.

So the only way a PO comes into being is: the approval engine decides on the `order`
ladder → the relay delivers `workflow.approval_decided` → this module asks
`quotations.public.approved_award` for the award that decision settled → the PO is written
from it.

## What one purchase order is

One award, one purchase order, one line. An RFQ carries exactly one item, so a quotation
has one rate, so a PO raised from it has one line. The line table exists all the same,
because Aarya's GRN and three-way match read lines (X5) and bulk orders and call-offs will
add more of them; a PO with one line today reads through the same interface as a PO with
twelve later.

Everything commercial is **copied** onto the PO when it is issued — rate, GST, freight,
other charges, advance, credit days, delivery days, and the computed values. The same
reason the requisition is copied onto the RFQ and the quote stores its own figures: the
purchase order is the contract, and a later edit anywhere upstream must not silently
change what was ordered.

## Numbering and versions

`PO-<year>-<0001>` per company, the same arrangement as `RFQ-`. `version` starts at 1.
Revisions are **not built** — see the open questions.

## Status

| Status | Means |
|---|---|
| `issued` | written by the approval, sent to the vendor, not yet acknowledged |
| `acknowledged` | the vendor has confirmed it (BR-402) |
| `cancelled` | withdrawn by the company, with a reason, before anything was delivered |
| `closed` | finished: `POST /{id}/close`, see "Closing an order" |

## The rules this module enforces

| Rule | What the code does |
|---|---|
| BR-401 | The PO is written by the relay handler on final approval of the award. There is no endpoint that creates one. |
| BR-402 | The vendor acknowledges; the acknowledgement is stored with its timestamp, the company's "awaiting acknowledgement" count falls, and the buyer is notified — the SQL function publishes into the buying company's stream and this module's relay handler writes the notice (ADR-0018). |
| PO-3 (founder) | **Nothing is issued to a vendor who is not approved**, checked again at issue, for an award and for a bulk call-off. |
| Approved quantity | An order that would pass the project's approved quantity is not issued: two requisitions can each fit alone and not together. |
| Not issued | The award is withdrawn, so another vendor can be awarded (a call-off's quantity goes back to its site), and whoever awarded or released it is told why. Nothing disappears silently. |
| Work | An award on a **service** requisition makes a **Service Order**, not a PO (founder, screen 12), through a port joined in `app/main.py`. Without the Service Orders licence the buyer is told that nothing was issued. |
| Material Master | Each order records its ordered quantity and its rate there, in its own transaction; a cancelled one records the cancelled quantity. |
| Cancelling | Refused once goods have arrived (any accepted quantity, or a challan waiting for its GRN), because a cancelled order cannot be billed. A fully rejected delivery does not count. The vendor is told, and the award no longer stands: award another vendor on the same RFQ, or close it and send a new one. One order per approval; one live order per award (po_0004). |

## The vendor's side

A vendor is a different tenant from the company that owns the PO row, so row-level
security cannot serve these reads: `purchase_orders_for_vendor()` and
`purchase_order_acknowledge()` are `SECURITY DEFINER` functions that refuse any session
whose `app.org_kind` is not `vendor`, and narrow on `app_current_org()` themselves. The
same arrangement as `rfq_invitations_for_vendor()` and `quotations_for_vendor()`.

Routes on the vendor's side are not capability-gated: the licence belongs to the buying
company and a vendor holds no entitlements of its own.

Nor do they carry a vendor permission. Any user of the vendor organisation may act on its
own orders, as any of them may submit a quote — the larger commitment of the two. A
vendor's roles are seeded by the access platform, whose tables this module may not write
to, so a permission declared here would be one nobody could ever hold.

## What is deliberately absent

- **No "received %" and no delivery figures.** They come from Aarya's GRN, which is not
  built. The list returns `received_quantity: null` with `"received_quantity"` named in
  `not_available`, never `0`, which would read as *nothing has arrived*.
- **No call-off link.** Bulk orders and call-offs are Aarya's and not built.
- **No PDF.** `print_view` returns everything a PO document needs — company, vendor,
  line, terms, the approval chain's identifier — and the front end renders it. Generating
  a PDF here would be a second document format to maintain for no gain.
- **No revision.** A revised PO raises a question nobody has answered: does it go back up
  the `order` ladder, and from which value? Inventing an answer would put a made-up
  approval rule inside a contract document.
- **No automatic close.** A person closes an order (below), even when all of it has arrived.

## BR-402's second half, and how it was closed

**The buyer is notified when a vendor acknowledges.** This was a gap until 7 Dec, because
both routes to it are shut to a vendor session: the outbox accepts only an event whose
organisation is the writing session's own, and `notifications.public.notify` requires the
same. The fix (ADR-0018) does not widen either rule. It adds one `SECURITY DEFINER`
function in core, `outbox_publish_on_behalf`, whose guard is a missing grant: the
application role — which serves every request, a vendor's included — may not call it, so
it is reachable only from inside another `SECURITY DEFINER` function written in a
migration. An unguarded entry point would have let a vendor forge
`workflow.approval_decided` into a buying company's stream.

So the only cross-tenant step is the event:

1. `purchase_order_acknowledge` stores the acknowledgement **and** publishes
   `purchase_orders.po_acknowledged` into the buying company's stream, inside the same
   `UPDATE ... RETURNING` guard — an acknowledgement that changed nothing publishes
   nothing;
2. the relay delivers it in that company's tenant context;
3. this module's own handler writes the notice with `notifications.public.notify`, which
   is ordinary there. No vendor session ever touches a buyer's notifications.

**Who is told.** BR-402 says *the buyer*, and names no person. The notice goes to the one
the record already names — whoever awarded the order — and a person who is no longer
active is skipped rather than guessed at. If the founder wants the procurement group
instead, that is the one line that changes.

**Dispatch details get no notice.** Only the acknowledgement has a rule behind it. What
the vendor says it sent is not a receipt, and no source asks for an alert, so none is
invented.

## The call-off order (26 Dec 2026)

An order now comes into being in **two** ways. The first is BR-401: an award, approved on
the `order` ladder. The second is a **site call-off** against a bulk order that was
already placed and already approved. `bulk_orders` publishes `call_off_released` with
everything the order needs at the bulk rate; this module raises it.

- **No approval runs, and none is missing.** The bulk order was approved at its whole
  value when it was placed, and a call-off draws on what was approved then. Sending every
  call-off back up the ladder would ask the same question twice.
- **Nothing is re-priced.** The rate, freight, GST, advance and credit days are copied as
  the event gives them: what the company agreed when it placed the bulk order is what the
  vendor is sent.
- **One order per call-off** is a database constraint (`uq_po_call_off`), so a repeated
  delivery of the event raises nothing new - the same guarantee the award side has.
- **The need-by date is the due date.** A call-off names the day the site needs the
  material. Where that day has already passed, the order is still issued and shows as
  overdue from the start, rather than being quietly moved.
- `purchase_orders.po_issued` now carries `call_off_id` (null for an award order), which
  is what `bulk_orders` reads to replace "PO not issued yet" with the order's number.

Because of this, the four columns that tie an order to its award are **nullable**, and a
check keeps every row honest: an order carries either the whole award chain or a call-off,
never both and never neither (migration `po_0003`). `source_reference` holds the one thing
copied across the boundary - "CO-2026-0007 against bulk order BPO-2026-0003" - so a
printed order can name where it came from without reading another module's tables.

## The received column (25 Dec 2026)

Receive Material arrived and publishes `received_by_order` — accepted quantity per order
line. The order screen now shows it: each line carries `received_quantity`, and the order
carries `received` with a status of `none`, `part` or `full` and how many of its lines are
complete.

There is deliberately **no single received quantity for a whole order**: one order can
carry cement in bags and steel in kilograms, and a number across both units would mean
nothing. A company that has not licensed Receive Material has no receipts reader at all,
and then `received` is null and `not_available` names it — because *nothing has arrived*
and *nobody is recording arrivals* are different statements about an order.

`receiving` already depends on this module, so this module may not import it back: the
reader is registered by the composition root (`wire_purchase_orders`) through
`ports.py`, and it answers None for a company without the licence.

## Closing an order (30 Dec 2026)

`POST /purchase-orders/{id}/close` (`purchase_orders.close`), an optional reason. Final. It
changes no figure: the order stays committed and received, and the vendor can still bill it.

- **Who** (founder, PO-2): the Project Manager in an EPC, civil or general-contractor company,
  the Procurement Manager in a manufacturing one; either where the company has not said what it
  is. The Super Admin always may. The business type is the company's own setting.
- **When** is still the founder's to settle. Until then: only when every line has been fully
  accepted. A company without Receive Material has no such record, so a written reason is
  required instead. An order that arrived short cannot be closed yet.

## Reminders (30 Dec 2026)

`po_ack`: not acknowledged a day after issue, to the vendor. `delivery`: due within the
company's delivery lead time, or late (urgent), to the vendor and the Engineers-in-charge;
never for an order fully accepted.

## Committed value (X12, 9 Dec 2026)

`committed` is what this company has committed through purchase orders, per project and
per month. Committed means an order exists — `issued`, `acknowledged` or `closed`; a
**cancelled** order commits nothing and is left out. It is deliberately not
`counts()["live_value_paise"]`, which is only what is still open: a delivered and closed
order is money this company committed, and a budget that forgot it would read as unspent.
It is **not** money spent — that is goods receipt and invoices, neither of which exists.
There is no per-department figure, because an order carries its project, not a
department. The project scope is the listing's own, so a person sees only the projects
they are on. Read by the Dashboard, the CEO Summary, Projects & Budget and Department
Views.

## Gaps this module still cannot close by itself

## Tables

`purchase_orders` — one row per PO. `purchase_order_lines` — one row per line, today
always one, carrying `line_ref`, `item_kind`, `item_ref`, quantity, rate, GST and the
computed values the three-way match needs.

## Public interface

```
CAPABILITY                            the licence this module needs
listing(db, actor, ...)               the Purchase orders tab
counts(db, actor)                     the four count boxes
committed(db, actor)                  X12: committed value per project and per month
get(db, actor, po_id)                 one PO with its lines
print_view(db, actor, po_id)          everything a PO document needs
po_lines(db, po_id)                   X5: what GRN and the three-way match read
cancel(db, actor, po_id, reason)      withdraw a PO, with a reason
for_vendor(db)                        vendor context: this vendor's POs
vendor_view(db, po_id)                vendor context: one of its POs (X3)
acknowledge(db, actor, po_id)         vendor context: confirm it (X4, BR-402)
record_dispatch(db, actor, po_id, …)  vendor context: dispatch date, LR or docket number
```

## Events

| Event | When | Who listens |
|---|---|---|
| `purchase_orders.po_issued.v1` | the approval generates the PO | vendor_portal, reporting, bulk_orders |
| `purchase_orders.po_cancelled.v1` | the company withdraws it | vendor_portal (tells the vendor), bulk_orders (gives a call-off back), reporting |
| `purchase_orders.po_closed.v1` | the company finishes it | nobody yet |
| `purchase_orders.call_off_refused.v1` | a call-off's order could not be issued | bulk_orders |
| consumed: `bulk_orders.call_off_released.v1` | a site calls off part of a bulk order | this module raises the call-off order |
| `purchase_orders.po_acknowledged.v1` | the vendor confirms the order | this module, for BR-402's notice |

`po_acknowledged` is the one event this module both publishes and consumes, and it is not
a round trip for its own sake: the publish happens in the *vendor's* session (the only
place that knows the vendor confirmed) and the consume happens in the *buyer's* (the only
place allowed to write the buyer's notice). The outbox is what carries it across. See
ADR-0018.

## The founder's answers of 11 December 2026

All three questions below were answered (see `docs/founder-requirements/founder-answers-11dec2026.md`). The third is built;
each is listed here with the part that still has to be settled before it can be.

1. **A revised PO: yes, it can be revised.** An amendment goes to the approval section and
   is **checked by the Super Admin**. *Still needed:* whether that approval is of the
   **full revised value** or only of the **change** — the amount is what decides which
   ladder step applies.
2. **Who closes a PO: the head of the company for that kind of work** — the **Project
   Manager** in a service business, the **Procurement Manager** in a materials or
   manufacturing business, which makes it the first rule in this module to depend on the
   company's business model. **Built 30 Dec** for a fully received order. *Still needed:* **on what** else they may close it — full delivery,
   their own decision, or a short-close with a written reason.
3. **A vendor suspended between award and approval: nothing may be issued.** A suspended
   vendor cannot be issued anything, so the PO is refused rather than raised. **Built 30 Dec.**

## Added for the approved design v2.5 (2 Jan 2027)

- **The order document**: a printable order with both parties, tax, totals and terms.
- **Standard terms** (`GET` / `PUT /terms`, right `purchase_orders.terms`): an order keeps the
  terms in force when it was issued, so a later change does not rewrite an old order.
- **For a vendor outside the portal** (`POST /{id}/for-vendor`, right `purchase_orders.record`):
  somebody here records the acceptance or dispatch, and the record says who did.
- `bought(db, actor, project_id)` is public: ordered and received value and quantity per
  material, read by Projects & Budget.
