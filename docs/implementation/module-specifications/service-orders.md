# Module specification — `service_orders` (optional): Service Orders and RA bills

Owner: Aarya · Sources: the reference prototype's Service Orders screen (order lines from the
Service Master, GST / TDS / retention %, payment days, running-account bills on measured and
certified quantity, retention released after completion), journey PDF p.29 (vendors submit
RA bills for service orders in the Vendor Portal), role-screen-access.md (rights).

## Decided (Aarya, 3 Dec 2026)
- A company may raise a service order directly to an approved vendor; the from-award path
  is added with Ayush's RFQ module.
- TDS and retention %: entered on each order (no fixed default) until the client gives
  standard rates.
- Retention release: as in the prototype — after the order is completed and every bill paid
  (part 2).
- The project link is optional and not checked until Ayush's projects module exists.
- Built in two parts.

## Part 1 — built (3 Dec 2026)

| Area | What it does |
|---|---|
| Order | `POST /service-orders` (`service_orders.create`): vendor (approved by this company), title, scope, site, optional project, GST / TDS / retention % (basis points), payment days (default 30), dates, terms, and 1–50 lines from the **Service Master** (service code, title, unit and SAC copied from it; switched-off services refused) with quantity (3 decimals) and rate. Numbered `SO-<year>-NNNN` per company. Value = Σ qty × rate. |
| Flow | draft (changeable, cancellable) → submit → **order approval ladder** (workflow, by value excluding GST) → approved → **release** → the vendor **acknowledges** → in progress (first RA bill) → **completed**. Released lines are fixed. On release, one `service_orders.quantity_ordered.v1` event per line (for the Service Master's "awarded / balance to award"). |
| RA bill | Submitted by the vendor in the portal (after acknowledging) or by the company: quantity done per line, never more than the line's balance. Amounts worked out in paise: work value = qty × rate; GST, TDS, retention = % of work value; net = work value + GST − TDS − retention. Numbered `RA-<order>-n`. |
| Certify | `…/ra-bills/{id}/certify` (`service_orders.certify`: Engineer-in-charge, Project Manager, Engineering Head, Procurement Manager): the measurement is checked; quantities may be corrected (amounts recomputed, bill marked "measurement corrected"). |
| Approve | `…/ra-bills/{id}/approve` (`service_orders.approve`: Project Manager, Engineering Head). |
| Reject | A submitted bill by a certifier, a certified one by an approver, with a reason; its quantity becomes free for a new bill. |
| Screens | Summary (open, in progress, completed, awaiting approval, value ordered, value billed, retention held, bills to certify / approve); order list (status, vendor, project filters); order detail with lines (ordered / billed / balance), totals, % billed and bills. |
| Vendor Portal | `GET /service-orders/me/orders` (own released orders with every company), the order detail (without internal approval data), acknowledge, submit RA bill. A vendor never sees drafts or another vendor's orders. |
| Rights | view: CEO, Procurement Manager and Officer, Project Manager, Engineer-in-charge, Engineering Head, Accounts; create / release: Procurement Manager and Officer, Project Manager; certify and approve as above. Super Admin: everything. |
| Privacy | Forced RLS; the vendor reaches only orders released to it. Every action is in the history log. |

## Part 2 — next
Vendor invoice against an approved bill, finance approval (payment approval ladder), payment
and UTR through the Party Ledger (bill and TDS lines in the ledger), retention release after
completion when every bill is paid, and the order closing automatically.

## Open questions for the client
| # | Question | Now |
|---|---|---|
| S1 | Standard TDS rate(s) / section for contractors | entered per order |
| S2 | Standard retention % and when it is released | entered per order; released after completion (prototype) |
