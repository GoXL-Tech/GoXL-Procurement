# Module specification — `receiving`: Receive Material (challans, GRN, service GRN, site purchases)

Owner: **Aarya** · Kind: core (`receiving.core`, on by default) · Depends on:
`purchase_orders`, `inventory`, `materials`, `vendors` · Source: prototype screen
"receiving" (screen 19, `frontend/prototype/meridian-procurement-suite.html`), screen
specifications §19, business rules BR-403 to BR-406, role-screen-access.md rows "Receive
Material" and "Record a goods receipt".

## The flow (as the prototype runs it)
1. **Expected deliveries.** Live purchase orders (issued or acknowledged) with material
   still to come. Overdue when the delivery date has passed. The vendor's dispatch date and
   LR / docket number from the portal are shown.
2. **Upload challan.** The vendor's delivery note: number, date, quantity as per challan,
   vehicle number, LR number, receiving store, photo or PDF (optional), remarks.
3. **Record GRN** against one challan: quantity received, quantity rejected, quality
   inspection (passed / passed with remarks / rejected), received-on date, remarks.
   Accepted = received − rejected.
4. **Service GRN.** The work executed and accepted at site against a service order the
   contractor has acknowledged, per line, with the measurement reference.
5. **Site purchase.** A small purchase (up to ₹50,000 with GST) bought at site without a
   PO: challan and vendor bill together; the bill goes straight to Accounts.
6. **Confirm receipt.** The engineering in-charge confirms each GRN, service GRN and site
   purchase.

## Built — part 1 (8 Dec 2026)
| Area | What it does |
|---|---|
| Count boxes | `GET /receiving/summary`: expected deliveries, overdue, challans waiting for a GRN, GRNs recorded, and (for people who confirm) GRNs waiting for confirmation. |
| Material deliveries | `GET /receiving/deliveries`: one row per open PO material line with ordered, received (accepted so far), pending, due date, overdue, dispatch details, challan counts and the stores the person may receive into. Small-store order lines are here too: received and billed the same way, but they are in no catalogue, so no stock moves. |
| Upload challan | `POST /receiving/orders/{po_id}/challans` (form + optional file, 10 MB, PDF / PNG / JPEG). The PO must be open; the store must belong to the PO's project and to the person; the date may not be in the future; the quantity must be above 0 and at most the pending quantity. **BR-403:** the same challan number for the same PO (ignoring case and spaces) is refused with 409. `GET /receiving/orders/{po_id}/challans`, `GET /receiving/challans/{id}`. |
| Record GRN | `POST /receiving/challans/{id}/grn`. One GRN per challan (409 for a second). Rejected may not exceed received; a "rejected" inspection rejects everything; the date may not be before the challan date or in the future; nothing above the pending quantity. Number `GRN-<year>-<0001>`. **BR-405:** stock goes up by the accepted quantity at the challan's store exactly once (the inventory movement is keyed on the GRN), at the PO's basic rate. The material's received quantity on the project is recorded in Material Master. |
| Event | `receiving.grn_recorded` (v1): GRN, PO, line, vendor, project, store, received / rejected / accepted, date. For the PO's received column and the three-way match with the invoice. |
| GRN list | `GET /receiving/grns` (newest first), `GET /receiving/grns/{id}`. |
| In-charge confirmation | `GET /receiving/grns?awaiting_confirmation=true` and `POST /receiving/grns/{id}/confirm` (optional remarks). Confirming twice: 409. |
| Who sees what (**BR-404**) | Store Manager and Store In-charge see only their own stores and the orders of those stores' projects. Everyone else sees the projects they may see. |
| Rights (acc_0016) | `receiving.view`: Procurement Manager, Procurement Officer, Project Manager, Engineer-in-charge, Engineering Head, Store Manager, Store In-charge. `receiving.record`: Procurement Manager, Procurement Officer, Engineer-in-charge, Engineering Head, Engineering Officer, Department Head, Store Manager, Store In-charge. `receiving.confirm`: Project Manager, Engineer-in-charge, Engineering Head. Super Admin by rule. |

## Decisions taken here
- **Pending = ordered − accepted** (the prototype's `Calc.grnQty`). Rejected material is
  still owed by the vendor, so it stays pending.
- **No over-receipt.** business-rules.md has no tolerance rule, so nothing above the
  pending quantity is accepted. If the company wants a tolerance (say +2 %), it is a rule
  to add in Organisation Setup.
- Orders are read through `purchase_orders.public.listing` **as the company itself**, then
  narrowed by the person's stores and projects, because a Store In-charge is usually not on
  the project team.

## Tables (`rcv_0001`, append-only, forced RLS per company)
`receiving_challans` (unique challan number per PO), `receiving_grns` (one per challan,
accepted = received − rejected checked by the database), `receiving_confirmations` (one per
GRN).

## Built — part 2 (9 Dec 2026)
| Area | What it does |
|---|---|
| Service GRN tab | `GET /receiving/service-orders`: service orders the contractor has acknowledged (acknowledged or in progress), each line with ordered, accepted till now and balance, the share of the order's value accepted, and the number of service GRNs. `available: false` when the company does not have Service Orders. |
| Record service GRN | `POST /receiving/service-orders/{id}/service-grns` (form): `lines` = JSON of order line id → quantity accepted in this entry (at least one, each at most the line's balance), date (not in the future), measurement / work-done reference, work area, contractor's representative, remarks, up to 5 files (measurement sheet, photos). Number `SGRN-<year>-<0001>`. Publishes `receiving.service_grn_recorded` (v1). `GET /receiving/service-grns`, `GET /receiving/service-grns/{id}`, `POST …/confirm`. |
| Site purchases (**BR-406**) | `POST /receiving/site-purchases` (form): project, the person's own store, department, approved vendor, challan number and date, material (free text, or picked from Material Master), quantity, unit, taxable value, GST % (0 / 5 / 12 / 18 / 28), bill number and date, challan and invoice files (up to 5 each). Total with GST above ₹50,000: refused, raise a requisition instead. The same challan of the same vendor: 409. Number `SPC-<year>-<0001>`. `GET /receiving/site-purchases`, `GET …/{id}`, `POST …/{id}/confirm`. |
| Bill to Accounts | The bill is posted to **Bills & Payables** as an ordinary bill (source `site`, `pay_0006`): on the party ledger, in the pending bills list, due 15 days after the bill date (prototype), paid through the payment approval ladder and Pay & UTR. The same bill number of the same vendor: 409. No bill number yet: system number `SPB-<0001>` and "bill awaited", as in the prototype. A company without Bills & Payables cannot record site purchases (422, nothing saved). |
| Stock | Picked from Material Master: stock goes up at the store once, at the taxable value per unit. Free-text material (consumables used at once): recorded without stock — the prototype adds no stock for site purchases. |
| In-charge queue | `GET /receiving/confirmations` (`receiving.confirm`): material GRNs, service GRNs and site purchases not yet confirmed, newest first. |
| Count boxes | `GET /receiving/summary` now adds material / service GRNs recorded, site purchases, and the in-charge's whole queue. |
| How it joins other modules | Service Orders and Bills & Payables are optional modules, so Receive Material reaches them through ports joined in `app/main.py` (`wire_receiving`), each checking the company's licence. |

## Decisions taken in part 2
- **Site purchases only from approved vendors** (Aarya, 9 Dec 2026). The prototype also
  lets a walk-in shop be typed in, but Accounts can pay only an approved vendor with a
  verified bank account; a walk-in shop is added as a vendor first.
- Service GRN and RA bills are separate, as in the prototype: the service GRN records work
  accepted at site; the contractor's RA bill is certified on the Service Orders screen.
- Confirmation routing per project — **built 10 Dec 2026 (founder, R-1)**, see below.

## Tables (`rcv_0002`, append-only, forced RLS per company)
`receiving_service_grns` and `receiving_service_grn_lines`, `receiving_site_purchases`
(total ≤ ₹50,000 checked by the database; one challan number per vendor),
`receiving_receipt_confirmations` (service GRN and site purchase), `receiving_attachments`.

## Open requisitions for Inventory (10 Dec 2026)
`receiving/demand.py` registers Inventory's source of open requisitions for its
over-procurement check: material requisitions the person may see that are not rejected,
withdrawn or already ordered (a purchase order, not cancelled, exists for their RFQ). It
reads only the public doors of Material Requisitions, RFQ, Purchase Orders and Material
Master, which is why `requisitions` and `rfq` were added to this module's `depends_on`
(Purchase Orders already needs both, so nothing new has to be licensed or installed).

## Still open
| Part | Notes |
|---|---|
| PO "received" column | The purchase-order screen can now read `receiving.public.received_by_order` or listen to `receiving.grn_recorded` (Ayush's module). |
| Over-receipt tolerance | Waiting for a business rule. |


## Who confirms, per project — built (founder, R-1, 10 Dec 2026)
Founder: the Project Manager / project owner decides, per project, whether a receipt is
confirmed by the department in-charge or by anyone with the confirm right.

| Area | What it does |
|---|---|
| Choice | `GET /receiving/projects/{id}/confirmation`: the mode, who set it, whether you may change it, and the project's departments with their heads. `PUT …` `{mode}`: `department_head` or `any_confirmer` (default). Only the project's Project Manager (project role, in scope) or the Super Admin; audited (`receiving.confirm_route_set`). Table `receiving_confirm_routes` (`rcv_0003`). |
| Department on each receipt | Material GRN (`department_id` in the JSON), service GRN and site purchase (`department_id` form field) record the project department they are for (one of the project's own, from Projects). On a `department_head` project it is required (422 without it). A site purchase with no department text takes the department's name. |
| `department_head` | Only the head of the receipt's department confirms it — the Project Manager and other heads get 403. The head needs no `receiving.confirm` right: they see the receipt, it is in their queue (`GET /receiving/confirmations`, `…?awaiting_confirmation=true`) and in their "awaiting confirmation" count. A department with no head falls back to anyone with `receiving.confirm`. |
| `any_confirmer` | As before: anyone with `receiving.confirm` on the project. |
| Earlier receipts | Keep no department; they are confirmed by anyone with the right. An order without a project (service orders) has no departments. |

## Opening the files kept with a receipt (2 Jan 2027)

Files kept with a receipt were stored but could not be opened again. Each now has a link
(five minutes, this person only), given to whoever may see the receipt:

- `GET /receiving/challans/{id}/file` is the challan's file.
- `GET /receiving/service-grns/{id}/files/{document_id}` is the measurement sheet and other
  files of a service GRN.
- `GET /receiving/site-purchases/{id}/files/{document_id}` is the challan photo or bill of a
  site purchase.

A `document_id` that is not one of that receipt's own files gives 404. Receive Material
shows an "Open …" button for each file: on the challans of an order, on Service receipts,
and on Site purchases.
