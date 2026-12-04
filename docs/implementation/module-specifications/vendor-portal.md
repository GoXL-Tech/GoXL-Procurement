# Module specification — `vendor_portal` (optional): Vendor Portal

Owner: **Aarya** · Kind: optional (`vendor_portal.core`) · Depends on: `vendors`, `rfq` ·
Source: journey PDF screen 14, prototype Vendor Portal ("Dashboard", "RFQs & quotations"),
traceability R-103, R-104, R-205, ownership register ("Vendor Portal: RFQs and quotes —
Aarya + Ayush").

The vendor's own screens. This module keeps **no tables**: RFQs are `rfq`'s (Ayush),
relationships are `vendors'`. It decides what a signed-in vendor may see and tells the
vendor's team when something arrives. The profile, documents, bank, team and invitation
tabs stay in `vendors`; service orders and the statement stay in their own modules.

## Built (4 Dec 2026): the RFQ inbox

| Area | What it does |
|---|---|
| What the vendor sees | Only RFQs **released** to it (never a draft or one pending release — prototype `status !== 'Pending Release'`), only from a company that **approves it now** (a suspended or blacklisted vendor sees none of that company's RFQs: R-103, R-205), each labelled with its company (R-104). Never the other vendors invited. Not released to it: **404**, never 403. |
| RFQ inbox | `GET /portal/rfqs` (filters: `status` open / closed, `company`): number, company, material, quantity and unit, required-by date, quotation deadline, days left, commercial terms, issued, reminded, closed, "deadline passed" (open but late). `GET /portal/rfqs/{id}`: one RFQ. |
| My quotation | `null` until Ayush's `quotations` module exists (contract X2) — never a made-up "not submitted". |
| Dashboard | `GET /portal/dashboard`: new RFQ invitations, open RFQs, closing in 2 days, companies, and "Action required" (new RFQ / reminder, quote by date), as the prototype's dashboard. "Quotations submitted" is `null` until quotations exist. |
| Notices | On `rfq.released` every active user of each invited vendor's team gets "New RFQ … from …" (kind action, link to the RFQ); on `rfq.closed` (only a released one) "RFQ … is closed". Written in the vendor's own context, once per RFQ (dedupe key), only while the company approves the vendor and still has RFQ Management. |
| Read side in `rfq` | `rfq_0002` adds `rfq_invitations_for_vendor()` (vendor context only, read only) and `rfq.public.invitations_for_vendor`. Read only; Ayush (RFQ owner) to confirm. |

## Waiting
| Tab / action | Waits for |
|---|---|
| Quote form, quotation PDF, "Submit revised rate" | `quotations`, `negotiation` (Ayush, X2) |
| Reminder notice to the vendor | `rfq` publishing an `rfq.reminded` event; the inbox already shows when the company chased |
| E-mail when "send via" is e-mail | the Notification Center's e-mail channel |
| Purchase orders, dispatch, invoices | `purchase_orders` (X3, X4), `invoices` |
| GST filing tab | GST Verification part 2 |
