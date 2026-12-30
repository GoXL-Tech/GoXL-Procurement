# Module specification — `vendor_portal` (optional): Vendor Portal

Owner: **Aarya** · Kind: optional (`vendor_portal.core`) · Depends on: `vendors`, `rfq`, `quotations`, `purchase_orders` (Receive Material and invoices are read through readers, not dependencies) ·
Source: journey PDF screen 14, prototype Vendor Portal ("Dashboard", "RFQs & quotations"),
traceability R-103, R-104, R-205, ownership register ("Vendor Portal: RFQs and quotes —
Aarya + Ayush").

The vendor's own screens. This module keeps **no tables**: RFQs are `rfq`'s, quotes `quotations`' and orders `purchase_orders`' (Ayush),
relationships are `vendors'`. It decides what a signed-in vendor may see and tells the
vendor's team when something arrives. The profile, documents, bank, team and invitation
tabs stay in `vendors`; service orders and the statement stay in their own modules.

## Built (4 Dec 2026): the RFQ inbox

| Area | What it does |
|---|---|
| What the vendor sees | Only RFQs **released** to it (never a draft or one pending release — prototype `status !== 'Pending Release'`), only from a company that **approves it now** (a suspended or blacklisted vendor sees none of that company's RFQs: R-103, R-205), each labelled with its company (R-104). Never the other vendors invited. Not released to it: **404**, never 403. |
| RFQ inbox | `GET /portal/rfqs` (filters: `status` open / closed, `company`): number, company, material, quantity and unit, required-by date, quotation deadline, days left, commercial terms, issued, reminded, closed, "deadline passed" (open but late). `GET /portal/rfqs/{id}`: one RFQ. |
| Dashboard | `GET /portal/dashboard`: new RFQ invitations (open and **not yet quoted**, as the prototype), open RFQs, closing in 2 days, quotations submitted, companies, and "Action required" (new RFQ / reminder, quote by date — only RFQs not yet quoted). |
| Notices | On `rfq.released` every active user of each invited vendor's team gets "New RFQ … from …" (kind action, link to the RFQ); on `rfq.closed` (only a released one) "RFQ … is closed". Written in the vendor's own context, once per RFQ (dedupe key), only while the company approves the vendor and still has RFQ Management. |
| Read side in `rfq` | `rfq_0002` adds `rfq_invitations_for_vendor()` (vendor context only, read only) and `rfq.public.invitations_for_vendor`. Read only; Ayush (RFQ owner) to confirm. |

## Built (25 Dec 2026): negotiation requests

| Part | What |
|---|---|
| Dashboard | `negotiation_requests` (the prototype's "Negotiation requests" box: rounds still taking this vendor's bid) and a **"Revised rate requested · RFQ-…"** task in Action required for each, linking to `/negotiations/me/requests`. `null` when Negotiation & Auction is not installed. Read through the `negotiation_requests` reader (`app.main.wire_vendor_portal`); the portal does not depend on the module. |
| The tab itself | `GET /negotiations/me/requests` and `POST /negotiations/me/rounds/{round_id}/bid` ("Submit revised rate"), in `negotiation` (see `negotiation.md`). |

## Built (5 Dec 2026): quotations (contract X2 with Ayush's `quotations`)

| Area | What it does |
|---|---|
| My quotation | Each inbox row carries `my_quotation` (id, status, basic and landed rate, total, submitted) or `null` = **not submitted**, and `can_quote` (open, deadline not passed, no quote yet). A quote is sealed once placed (BR-304), so there is no "Revise". |
| Quote form | Ayush's: `POST /quotations/rfqs/{id}/quote` (vendor only, eligibility re-checked). The portal reads the result through `quotations.public.quotes_for_vendor`. |
| My quotations | `GET /portal/quotations`: this vendor's quotes, newest first, with RFQ number, company, material, quantity, unit, RFQ status and "valid till". Only from companies that approve the vendor now (a suspended vendor's quotes leave the portal with the company, as its RFQs do). |
| Quotation document | `GET /portal/quotations/{id}/document`: what the prototype's quotation PDF shows — the vendor's letterhead (name, address, GSTIN, PAN, contact; `vendors.public.own_letterhead`), RFQ reference, date, validity, line (material, make, quantity, unit, rate, amount), freight, other charges, GST, total, delivery ("N days from PO date"), payment terms ("10% advance, balance 30 days from invoice"), technical compliance. The screen renders it; no PDF is stored. |
| Dashboard count | "Quotations submitted": the vendor's quotes on RFQs it can see (prototype "all time"). |

## Built (7 Dec 2026): purchase orders (contracts X3, X4 with Ayush's `purchase_orders`)

| Area | What it does |
|---|---|
| Purchase orders tab | `GET /portal/purchase-orders` (filter `status`: open / closed / cancelled), `GET /portal/purchase-orders/{id}`: the vendor's own orders, newest first — number, company, material, quantity, unit, value, payment terms, delivery due (and `overdue`), dispatch date and LR / docket number, status, lines. `received_quantity` is `null` until Receive Material (goods receipt) exists — never a made-up zero. Another vendor's order: 404. |
| Which orders | Every order issued to the vendor, **even if the company later suspends it**: a PO is an issued contract, the goods are still owed and paid for. (RFQs and quotes leave the portal with the company; orders do not.) |
| Acknowledge, dispatch | Ayush's vendor routes: `POST /purchase-orders/vendor/{id}/acknowledge` (BR-402) and `.../dispatch` (date, LR / docket no.). The portal says when each button applies, as the prototype: `can_acknowledge` (issued), `can_dispatch` ("Mark dispatched": acknowledged and not yet dispatched). |
| Dashboard | "Awarded POs" (count and value, cancelled left out), "Deliveries scheduled" (open orders), and "Acknowledge PO-…" in Action required. |
| Notice | On `purchase_orders.po_issued` every active user of the vendor's team gets "New purchase order … from …" (kind action, link to the order), once per order. On `po_cancelled` the team is told not to deliver, with the reason; on `service_orders.order_released` it is asked to acknowledge the service order. |

## Built (10 Dec 2026): received, invoiced and "Invoice due"

| Area | What it does |
|---|---|
| Received on each order | The purchase orders tab (prototype "Received") now gives, per order and per line, `received_quantity` (accepted at goods receipt), `invoiced_quantity` (any invoice not returned), `to_invoice_quantity` (accepted, capped at the ordered quantity, less invoiced) and `can_invoice`. A company that does not run Receive Material or purchase invoices gets `null` for that figure, never 0. |
| Dashboard | "Invoices submitted" and how many are paid (`invoices_submitted`, `invoices_paid`; prototype "Invoices submitted · N paid"), and an "Invoice due · PO-…" task in Action required for each order with accepted goods not yet invoiced (links to the invoice form `/invoices/me/orders/{id}`). |
| How it reads them | Receive Material and purchase invoices are optional and the portal does not depend on them. `app.main.wire_vendor_portal` registers readers in `vendor_portal/progress.py`, each checking the buying company's licence. For the vendor's own orders only, the portal switches into the buying company's records, reads the figures and switches back (the same pattern as the vendor's invoice form). |
| Buyer rating | The prototype's "Buyer rating" box (overall /100, on-time %): `buyer_rating` is the vendor score (founder decision VP-1, see `reporting.md`) on the vendor's own orders, overall and per company. The **price** part is left out here: it compares the vendor's quote with every other quote, which a vendor may not see. So the vendor's rating is delivery, quality and terms; `not_available` says so. Receipt dates are read inside the buying company's records, like the "Received" column. |

## Waiting
| Tab / action | Waits for |
|---|---|
| Reminder notice to the vendor | `rfq` publishing an `rfq.reminded` event; the inbox already shows when the company chased |
| E-mail when "send via" is e-mail | the Notification Center's e-mail channel |
