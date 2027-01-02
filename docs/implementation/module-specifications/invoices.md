# Module specification — `invoices`: purchase invoices and the three-way match

Owner: **Aarya** · Kind: optional (`invoices.core`, on by default) · Depends on:
`purchase_orders`, `receiving`, `payables`, `vendors` · Source: prototype screen "POs,
Delivery & Invoices", tab "Invoices & 3-way match" (`invModal`, `matchModal`,
`Calc.invoiceCalc`, `Calc.match` in `frontend/prototype/meridian-procurement-suite.html`),
screen specifications §18, business rules BR-501 to BR-507, role-screen-access.md rows "POs,
Delivery & Invoices" and "Verify an invoice".

Aarya's half of the shared screen. Ayush's `purchase_orders` writes the order; this module
reads it through `purchase_orders.public` (`listing`, `po_lines`, `for_vendor`) and the
accepted quantity through `receiving.public.received_by_order`.

## The flow (as the prototype runs it)
1. **Submit invoice.** Normally the vendor, from the Vendor Portal; Accounts may record it
   on the vendor's behalf. Allowed once goods have been received on the order and while
   some ordered quantity is not yet invoiced. Invoice number, date, and per PO line the
   quantity and rate; the freight charged. Basic = qty × rate; GST at the PO line's rate
   (freight at the order's rate); total = basic + freight + GST.
2. **Run verification** (Accounts) — the three-way match, **BR-501**. For each line:
   - invoiced quantity + this order's earlier verified / approved / paid invoices ≤
     **GRN-accepted** quantity;
   - the same ≤ the **PO quantity**;
   - rate within the company's **3-way match tolerance** of the PO rate (Organisation
     Setup; Simple flow 2 %, Small business 5 %, Mid-size 2 %, Large 1 %);
   - freight not above the PO's freight pro-rata by more than max(₹500, 5 %).
   All pass → **verified**. Otherwise → **mismatch**, with the list of issues.
3. **Mismatch** holds the invoice (**BR-502**) until it is corrected (verification is run
   again — for example after more goods are received) or **overridden with a mandatory
   comment** (kept in the audit trail), or it is returned to the vendor.
4. **Verified** → posted to the **Party Ledger** (total owed) and sent to the **payment
   approval ladder** by amount (**BR-506**). GST hold blocks it (**BR-504**). Approved →
   **approved**. Rejected → the invoice is returned to the vendor and its ledger lines are
   reversed.
5. **Pay & UTR.** Accounts records the payment of the total with mode and UTR → **paid**.
   Nothing is sent to a bank (**BR-507**, ADR-0008).

Statuses: `submitted` → `verified` | `mismatch` → `approved` → `paid`; `returned` from
submitted, mismatch or verified.

## Built (9 Dec 2026)
| Area | What it does |
|---|---|
| Invoices tab | `GET /invoices` (newest first; `status` = `to_action` / submitted / mismatch / verified / approved / paid / returned; `po_id`; `project_id`): invoice, date, PO, vendor, project, basic, freight, GST, total, due date, status, the match issues and override note. |
| Count box | `GET /invoices/summary`: **Invoices to action** (submitted, mismatch, verified, approved) with their value, the **mismatch** count, and a count per status. |
| Record invoice form | `GET /invoices/orders/{po_id}`: per PO line the ordered, GRN-accepted and already invoiced quantity, the PO rate and GST, a suggested quantity (accepted − invoiced), and `can_invoice`. |
| Record on the vendor's behalf | `POST /invoices/orders/{po_id}` (Accounts): `invoice_no`, `invoice_date`, `lines` [{`line_ref`, `qty`, `rate_paise`}], `freight_paise`. A cancelled order, an order with nothing received or already fully invoiced: 409. A line not on the order, a zero quantity or rate, a future date: 422. Due date = invoice date + the order's credit days. |
| **BR-503** duplicates | The same invoice number from the same vendor (ignoring case and spaces): 409. A returned invoice frees its number. Another invoice of the vendor with the same date and amount is **flagged** by the match as a possible duplicate. |
| File | `POST /invoices/{id}/file`: the invoice PDF or photo (10 MB, PDF / PNG / JPEG). |
| Three-way match | `GET /invoices/{id}`: the PO, GRN and invoice side by side per line (PO qty and rate, GRN-accepted, invoiced before, this invoice), each check pass / fail, the rate variance, the freight check, the issues and the tolerance used. |
| Verify / override / return | `POST /invoices/{id}/verify`, `POST /invoices/{id}/override` {`note`} (only a mismatch), `POST /invoices/{id}/return` {`reason`} (withdraws an open payment approval and reverses the ledger). |
| Payment | `POST /invoices/{id}/pay` {`paid_on`, `mode`, `utr`} (`payables.pay`): only an approved invoice, not on GST hold; recorded against the vendor's bank account verified by the company; appears in Payments. The payment approval's decision is applied by the relay (`workflow.approval_decided`), and caught up on read and before paying. |
| Bills & Payables | Every unpaid invoice is a pending bill (kind `invoice`, due date, order reference). **Delivered, not yet invoiced (9 Dec):** per order, the value of the quantity accepted at GRN — its share of the order total incl. freight and GST, each line weighed by its basic value — less every invoice not returned, never below zero; plus the value still to be delivered on live (issued / acknowledged) orders. By project when the screen filters by project (prototype). |
| GST Verification | Every invoice not returned is offered for GSTR-2B matching; a GST hold blocks payment approval and payment (BR-504). |
| Vendor Portal | `GET /invoices/me` (the vendor's invoices across companies, with status and the return reason), `GET /invoices/me/orders/{po_id}` (what it can still invoice), `POST /invoices/me/orders/{po_id}` (submit). Only the vendor's own orders; anything else is 404. |
| Events (v1) | `invoices.invoice_submitted`, `invoices.mismatch_found` (for the notification centre's D-3 "three-way-match failures"), `invoices.invoice_verified`, `invoices.invoice_paid`. |
| Public | `summary`, `invoiced_by_order` (invoiced qty per PO line), `invoiced_spend` (verified invoices per project and month: total, taxable, paid — the dashboard's actual spend on material). |
| Rights (acc_0018) | `invoices.view`: CEO, Procurement Manager, Procurement Officer, Project Manager, Engineer-in-charge, Engineering Head, Engineering Officer, Department Head, Accounts / Finance, Store Manager (not the Store In-charge: the prototype hides the tab from that role). `invoices.verify` (record on behalf, verify, override, return): Accounts / Finance. Paying needs `payables.pay`. Super Admin by rule. |
| Who sees what | Accounts (verify or pay) works company-wide. Everyone else sees the invoices of the projects they may see. |

## Decisions taken here
- **Multi-line orders.** The prototype's PO has one material; a real PO has lines, so the
  invoice is entered per PO line and the match runs per line. Freight pro-rata is the PO
  freight × (this invoice's quantity at PO rates ÷ the PO's basic value).
- **Earlier invoices counted** are those verified, approved or paid (the prototype's
  `prevInv`). A submitted or mismatched one does not use up quantity.
- **No TDS on purchase invoices.** The prototype pays the invoice total; TDS on goods
  (section 194Q) is not in the sources. The ledger posting carries 0 TDS.
- **Returned is final for that record.** The vendor submits a corrected invoice; the
  returned number is free again.
- **Tolerance** is read from Organisation Setup (`match_tolerance_bp`, own setting or the
  rule preset's), defaulting to 2 % — `organisations.public.match_tolerance_bp`.

## Tables (`pinv_0001`, forced RLS per company)
`purchase_invoices` (unique vendor + invoice number while not returned; total = basic +
freight + GST checked by the database), `purchase_invoice_lines` (append-only). The
function `purchase_invoices_for_vendor()` serves the vendor's own rows across companies.

## Not built / open
- The PO screen's *received* column and its own "Invoices to action" box are in Ayush's
  `purchase_orders`; they can now read `receiving.public.received_by_order` and
  `invoices.public.summary` / `invoiced_by_order`.
- Credit notes and debit notes against an invoice are not in the sources.

## Opening the bill file (2 Jan 2027)

A bill file attached to an invoice used to be stored but could never be opened again:
nothing made a download link for it.

- `GET /invoices/{id}/file` gives a link to the bill file to anyone who may see the
  invoice (the same project check as opening it). The link is the documents module's usual
  one: five minutes, for this person only. No file gives 404.
- `GET /invoices/me/{id}/file` gives the vendor a link to the bill of one of its own
  invoices. `purchase_invoices_for_vendor()` now also returns `document_id`
  (migration `pinv_0002`). Another vendor gets 404.
- The invoice page shows `bill_file` (the file's name). The company sees "Open the bill" and,
  while the invoice can still be checked, "Replace the bill". The vendor's invoice list
  shows "Open the bill" where a file is attached.
