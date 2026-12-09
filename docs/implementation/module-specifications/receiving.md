# Module specification — `receiving`: Receive Material (challans and GRN)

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
4. **Confirm receipt.** The engineering in-charge confirms the GRN.

## Built — part 1 (8 Dec 2026)
| Area | What it does |
|---|---|
| Count boxes | `GET /receiving/summary`: expected deliveries, overdue, challans waiting for a GRN, GRNs recorded, and (for people who confirm) GRNs waiting for confirmation. |
| Material deliveries | `GET /receiving/deliveries`: one row per open PO material line with ordered, received (accepted so far), pending, due date, overdue, dispatch details, challan counts and the stores the person may receive into. |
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

## Not built yet — part 2
| Part | Notes |
|---|---|
| Service GRN tab | GRN against service orders (work done, certified quantity). |
| Site purchases (≤ ₹50,000, **BR-406**) | Small local purchases at site; the bill goes to Accounts. |
| PO "received" column | The purchase-order screen can now read `receiving.public.received_by_order` or listen to `receiving.grn_recorded` (Ayush's module). |
| Over-receipt tolerance | Waiting for a business rule. |
