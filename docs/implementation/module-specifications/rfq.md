# Module specification — `rfq` (RFQ Management)

Owner: **Ayush** · Kind: optional (`rfq.core`) · Depends on: `requisitions`, `vendors`
(both hard) · Consumers: quotations, the Vendor Portal · Source: founder journey PDF
p.23–25, screenshots 13 and 13a.

## What it is

Asking approved vendors for a rate. One RFQ comes from one approved requisition, as the
screen's "pick a requisition" says. What the requisition asked for is **copied onto the
RFQ** when it is made: a vendor quotes against what it was sent, and a later edit upstream
must not silently change the question.

## Built

| Area | What it does |
|---|---|
| From a requisition | Only an **approved** requisition goes out. One live RFQ per requisition; a closed or cancelled one frees it to be asked again, **unless a vendor was awarded on it** (award waiting for approval, or approved): then it is already bought, stays out of the queue and a second RFQ is refused. Cancelling the order frees it. Also refused when the project's approved quantity has been ordered since. |
| At least two vendors | The founder's rule. An RFQ cannot go to one. |
| Only approved vendors | `vendors.public.is_eligible` decides, never this module. It is asked **again at release**, not only when the vendor was added, so a vendor suspended in between does not receive the RFQ (ADR-0004, contract X1). A test pins it. |
| The release rule | A Procurement **Manager** (`rfq.release`) releases at once. An **Officer** prepares and hands it over: the RFQ waits as `pending_release`. Nothing reaches a vendor until the status is `open`. |
| Deadline | An RFQ goes out with a quotation deadline, and not with one already past. |
| The screen's tabs and boxes | `GET /rfq/queue` (approved requisitions with no live RFQ), `GET /rfq/counts` (awaiting RFQ, open, pending release, closed), `GET /rfq` filtered by project and status. |
| Suggested vendors | `GET /rfq/suggested-vendors/{requisition_id}` (or `?project_id=` for a bulk RFQ): approved vendors, best first, by the prototype's ranking: performance score out of 100, +12 in the project's own state or +6 if the vendor serves it, +4 for a manufacturer. A vendor with no score yet is ranked as an average one and says "no performance record yet". Without Analytics & Reports there are no scores and only the points count. |
| Chase and close | "Send reminder" records that the vendors were chased; closing an open RFQ closes it, closing one that never went out cancels it. |
| Who sees what | `rfq.view_all` sees every RFQ of the company — which is what a procurement officer holds, since they work across projects. Everyone else sees the RFQs of the projects they are on, and an RFQ they may not see answers **404, not 403**. |
| Events | `rfq.released` (with the vendors and the deadline) and `rfq.closed`, delivered by the relay. |

## Endpoints (`/api/v1/rfq`)

```
GET  /rfq/counts                       the four count boxes          rfq.view
GET  /rfq/queue                        the requisition queue tab     rfq.view
GET  /rfq/suggested-vendors/{req}      who could quote, and why      rfq.view
GET  /rfq                              list (project, status)        rfq.view
POST /rfq                              create from a requisition     rfq.create
GET  /rfq/{id}                         one RFQ with its vendors      rfq.view
PUT  /rfq/{id}/vendors                 change who is invited         rfq.create
POST /rfq/{id}/submit                  an Officer hands it over      rfq.create
POST /rfq/{id}/release                 send it to the vendors        rfq.release
POST /rfq/{id}/remind                  chase the vendors             rfq.create
POST /rfq/{id}/close                   close or cancel               rfq.create
```

## The Negotiation stage (26 Dec 2026)

An RFQ carries `in_negotiation`, from Negotiation & Reverse Auction, on the queue and on
the detail. It is `true`, `false`, or **`null` where there is nobody to ask** - no
Negotiation licence, or the module is not installed - and null is not false: the screen
then shows no stage at all rather than claiming an RFQ is not in a negotiation nobody
could have held.

Negotiation publishes one RFQ at a time, so a listing asks once per row. If that becomes
a cost on a long queue, the thing to ask for is a reader that takes many ids, not a copy
of its tables here.

## Bulk RFQ (30 Dec 2026)

`POST /rfq/bulk` asks at least two approved vendors for one rate on a large quantity that sites
call off until a date. It has no requisition (`requisition_id` is null) and keeps the contract in
`bulk`: material, quantity, valid-till, call-off notice, smallest call-off, terms and site
allocations, checked by Bulk Orders' own rules (`bulk_orders.public.prepare`, wired in
`app.main`). The vendors are told the total quantity, the validity and the notice, never the
sites. From there it is an RFQ like any other: quotes, comparison, negotiation, award, approval.
The approved award makes a **bulk order**, not a purchase order. Needs the Bulk Orders licence.

## Reminders (30 Dec 2026)

`rfq_deadline`: each invited vendor that has not quoted, when the deadline is within the
company's RFQ lead time, in its own portal; once the deadline has passed, whoever made the RFQ.

## Not built yet

1. **The quotes themselves.** A vendor submitting a rate is the `quotations` module and the
   Vendor Portal, under contract X2. "Quotes received" is therefore not among the counts
   yet, and neither is opening a comparison.
2. **AI vendor matching.** The "why matched" line is a plain statement of facts (state, type,
   performance score), not written by AI.
3. **The Final approval tab**, where Finance or the CEO approve and the order releases
   automatically. That is the `order` approval ladder plus purchase orders, neither of
   which exists here yet.
4. ~~**Bulk RFQ**~~ **built 30 Dec 2026**, above.
5. **Delivering the invitation.** The RFQ is marked as sent and the event is published; an
   e-mail or portal notice to the vendor waits on the Vendor Portal's RFQ inbox.
6. **"Simulate vendor responses"** is a prototype device and, per the production note, does
   not exist here.

## Questions

| # | Question | Now |
|---|---|---|
| F-1 | May an RFQ cover several requisitions at once? Real buying often batches them. | One requisition, one RFQ, as the screen says. |
| F-2 | What happens to an RFQ whose deadline passes with no quotes — does it close itself? | Nothing automatic; somebody closes it. |
| F-3 | Should a vendor suspended *after* release be withdrawn from an open RFQ? | No rule; the check is at release. |

## Added for the approved design v2.5 (2 Jan 2027)

- **One RFQ for a package** (`POST /package`): an RFQ per line, sent to the same vendors with
  the same deadline.
- **Reminders** go only to invited vendors who have not quoted; `rfq.reminded` is published.
- A Project Manager may start an RFQ by default (`acc_0029`). Releasing it stays with the
  Procurement Manager.
