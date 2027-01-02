# Module specification — `service_orders` (optional): Service Orders and RA bills

Owner: Aarya · Sources: the reference prototype's Service Orders screen (order lines from the
Service Master, GST / TDS / retention %, payment days, running-account bills on measured and
certified quantity, retention released after completion), journey PDF p.29 (vendors submit
RA bills for service orders in the Vendor Portal), role-screen-access.md (rights).

## Decided (Aarya, 3 Dec 2026)
- A company may raise a service order directly to an approved vendor, or it comes from an
  approved award (see "From an award").
- TDS and retention %: entered on each order (no fixed default) until the client gives
  standard rates.
- Retention release: as in the prototype — after the order is completed and every bill paid
  (part 2).
- The project link is optional. Since 4 Dec it is checked against Ayush's projects module (see below).
- Built in two parts.

## Part 1 — built (3 Dec 2026)

| Area | What it does |
|---|---|
| Order | `POST /service-orders` (`service_orders.create`): vendor (approved by this company), title, scope, site, optional project, GST / TDS / retention % (basis points), payment days (default 30), dates, terms, and 1–50 lines from the **Service Master** (service code, title, unit and SAC copied from it; switched-off services refused) with quantity (3 decimals) and rate. Numbered `SO-<year>-NNNN` per company. Value = Σ qty × rate. |
| Flow | draft (changeable, cancellable) → submit → **order approval ladder** (workflow, by value excluding GST) → approved → **release** → the vendor **acknowledges** (in the portal, or the company records it for a contractor who said yes by telephone or e-mail) → in progress (first RA bill) → **completed**. Released lines are fixed. On release, one `service_orders.quantity_ordered.v1` event per line (for the Service Master's "awarded / balance to award"). |
| RA bill | Submitted by the vendor in the portal (after acknowledging) or by the company: quantity done per line, never more than the line's balance. Amounts worked out in paise: work value = qty × rate; GST, TDS, retention = % of work value; net = work value + GST − TDS − retention. Numbered `RA-<order>-n`. |
| Certify | `…/ra-bills/{id}/certify` (`service_orders.certify`: Engineer-in-charge, Project Manager, Engineering Head, Procurement Manager): the measurement is checked; quantities may be corrected (amounts recomputed, bill marked "measurement corrected"). |
| Approve | `…/ra-bills/{id}/approve` (`service_orders.approve`: Project Manager, Engineering Head). |
| Reject | A submitted bill by a certifier, a certified one by an approver, with a reason; its quantity becomes free for a new bill. |
| Screens | Summary (open, in progress, completed, awaiting approval, value ordered, value billed, retention held, bills to certify / approve); order list (status, vendor, project filters); order detail with lines (ordered / billed / balance), totals, % billed and bills. |
| Vendor Portal | `GET /service-orders/me/orders` (own released orders with every company), the order detail (without internal approval data), acknowledge, submit RA bill. A vendor never sees drafts or another vendor's orders. |
| Rights | view: CEO, Procurement Manager and Officer, Project Manager, Engineer-in-charge, Engineering Head, Accounts; create / release: Procurement Manager and Officer, Project Manager; certify and approve as above. Super Admin: everything. |
| Privacy | Forced RLS; the vendor reaches only orders released to it. Every action is in the history log. |

## Part 2 — built (4 Dec 2026): invoice, finance, payment, retention, closing

Checked against the prototype (Raise tax invoice → Finance review with verification checks
and "Return to vendor" → approvals → Pay & UTR; retention released after completion when
every bill is paid; the order closes) and the documents (BR-502, BR-506, ADR-0008).

| Step | What happens |
|---|---|
| Tax invoice | For a bill the Project Manager approved: invoice number (unique on the order), date, taxable value, GST — raised by the vendor in the portal, or recorded by the company on its behalf. |
| Finance review | `GET …/ra-bills/{id}/checks`: taxable value matches the certified bill (±₹1), GST at the order's rate (±₹1), seller GSTIN on file, no billing above the order value. Accounts (`payables.pay`) **verifies**: a failed check needs a comment to override, otherwise the bill is held (BR-502). Or **returns** it to the vendor with a reason. |
| Ledger | On verification the bill is posted to the Party Ledger at the **certified** amounts: work + GST owed (credit), TDS deducted (debit). Retention stays in the balance. |
| Payment approval | The bill's net payable goes to the **payment approval ladder** (BR-506). If it is rejected or withdrawn, the bill returns to "approved" and its ledger lines are reversed. |
| Pay & UTR | Accounts records the payment of a cleared bill (net amount) to the vendor's bank account verified by the company, with mode and UTR; it appears in Payments (kind "against bills") and is matched with the bank like any other payment. Nothing is sent to a bank (ADR-0008). |
| Retention | After the order is completed and every bill is paid: Accounts requests the release (payment approval ladder), then records it (kind "retention"). |
| Closing | Completed + every bill paid + retention released (or none held) → **closed** automatically. |
| Vendor | Raises its invoice in the portal; sees each bill's status, and the bill, TDS, payment and retention lines in "My statement". |

Payables gained `post_bill`, `reverse_bill` and `pay_bill` (pay_0003: payment kinds
`against_bills` and `retention`, with the paying module's record).

## Links to projects and Service Master — built (4 Dec 2026)
| Area | What it does |
|---|---|
| Project | An order may name a project only if it is one of this company's (`projects.public.get`) and not closed; checked on create and on edit. |
| Awarded quantity | On **release**, each line whose service is on the order's project is reported to Service Master's quantity ledger (`services.public.record_awarded_quantity`, kind `awarded`), once per order line (`service_order:<id>:line:<n>`), in the release's own transaction. This fills the prototype's "Awarded" column. A service not on the project's list, or an order with no project, counts nowhere. Drafts and cancelled orders never count: an order can be cancelled only before release. |
| Cancelled quantity | Not reported yet: a released order cannot be cancelled or short-closed. When that is added, it reports kind `cancelled`. |

## From an award — built (30 Dec 2026)
A service requisition ends in a Service Order after its award is approved (founder,
screen 12; the prototype's `genPO`). Purchase Orders hands the award to
`service_orders.public.create_from_award`, joined through `app/main.py`.
- Already approved on the order ladder, so it starts `approved` and is **released at once**
  with the company's standard TDS and retention. If those are not set yet (S1 / S2) it waits,
  and whoever awarded it is told; it takes the standard when it is released.
- One line, in the requisition's own words, at the approved landed rate, with the RFQ number
  as its code: it names no Service Master item, so it does not count in "Awarded" there.
- Cancelled before release: the award no longer stands and the work can be awarded again.
- Release, of any order, is refused when the vendor is not approved (founder, PO-3).

## Receive Material — Service GRN (9 Dec 2026)
`service_orders.public.orders_for_receipt(db)` gives Receive Material the orders whose work
can be received at site (acknowledged or in progress) with their lines, joined through
`app/main.py`. The service GRN is recorded there; it does not change RA billing.

## Company standard TDS and retention — built (founder, S1 / S2, 10 Dec 2026)
Founder: the company decides its standard TDS (section and rate) and retention, and they
must be set before orders are released.

- `GET /service-orders/standards` (anyone who sees service orders): whether it is set, the
  standard `tds_section`, `tds_bp`, `retention_bp`, and the TDS choices.
- `PUT /service-orders/standards` `{tds_section, retention_bp}` — new permission
  `service_orders.standards`, no role defaults (Super Admin). Audited
  (`service_orders.standards_set`). Table `service_order_standards`, one row per company.
- TDS choices are the prototype's (new order form): `194C_individual` 1% (individual /
  HUF contractor), `194C_company` 2% (company / firm contractor), `194J` 10%
  (professional / technical fees), `none` 0%. The choice sets the rate.
- A new order takes the company standard when the form gives no TDS / retention; the form
  can still pick another TDS choice or retention % for that order (prototype). Each order
  keeps its `tds_section`; a rate given alone sets the choice that has it. A choice and a
  different rate together are refused (422).
- **Release is refused (409)** while the company has not set its standard, or the order's
  TDS has no section (an old order with a rate outside the choices — change it first).
- Retention is still released after completion when every bill is paid (prototype).

## Open questions for the client
| # | Question | Now |
|---|---|---|
| S3 | GST hold (BR-504) blocks payment approval | added when GST Verification is built |

## Counted as committed (30 Dec 2026)

`service_orders.public.committed(db, actor)` gives what is committed through service orders per
project and per month, in the shape of the purchase orders' figure. Committed means released to
the vendor or later (released, acknowledged, in progress, completed, closed); drafts, orders
waiting for approval and cancelled ones do not count. Projects & Budget, the Dashboard, the CEO
Summary, the assistant and the project and budget reports add the two.

## Added for the approved design v2.5 (2 Jan 2027)

- **Straight from an approved requisition**, without an RFQ, where the contractor is already
  known. The requisition is then closed to an RFQ.
- **The order document** (`GET /service-orders/{id}/document`).

## A contractor who says yes outside the portal (2 Jan 2027)

Many contractors accept on the telephone or by e-mail and never open the Vendor Portal. Until
an order is accepted its work cannot be received at site (Service GRN lists only accepted and
in-progress orders) nor the order completed. So, as on a purchase order ("Vendor has
accepted"), a person who may create service orders can press **Contractor has accepted** on a
released order (`POST /service-orders/{id}/accepted-for-vendor`, optional note of how they
said yes, `so_0007`). The order becomes acknowledged, marked `acknowledged_for_vendor`, with
who recorded it and when, and the audit trail has `service_orders.order_accepted_for_vendor`
with the note. The contractor sees the order accepted (not the company's note) and cannot
accept it again; an order the contractor already accepted cannot be recorded again.
