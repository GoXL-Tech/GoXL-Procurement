# Module specification — `vendors` (optional)

Owner: Aarya (Workstream B) · Consumers: rfq, quotations, purchase_orders (contract X1),
vendor_portal · Status: **step 1 built** (PR 7) — registration, global verification,
buyer relationships, eligibility. ADR-0004 is the design.

## Built in step 1

| Area | What it does |
|---|---|
| Vendor self-registration | `POST /vendors/register` with an OTP signup ticket. Name, GSTIN and at least one category required (BR-101); GSTIN/PAN format and PAN-in-GSTIN checked; one vendor per GSTIN (BR-105). Creates the vendor organisation, its global profile, the registrant with the Vendor role. All or nothing. |
| Vendor's own profile | `GET/PATCH /vendors/me/profile` — contact, address, kind, type, categories, payment terms, certificate names. Legal name, GSTIN and PAN are not editable (D15 needs the documents flow). `GET /vendors/me/verification` shows status and history. |
| Layer A (GoXL) | `/platform/vendors` list and detail; `approve`, `suspend`, `reinstate`, `blacklist` (reason required for suspend/blacklist). First approval activates the vendor organisation. |
| Layer B (each buyer) | Directory search (`/vendors/directory`), invite by GSTIN or id, vendor accepts/declines, buyer `approve`, `reject`, `request_info`, `suspend`, `reinstate`, `deactivate`; vendor answers info requests. Buyer-side vendor code (unique per buyer), categories and payment terms. Counts for screen 06 at `/vendors/relationships/summary`. |
| Eligibility (X1) | `vendors.public.is_eligible(db, buyer, vendor)` and `eligible_vendors(db, buyer, categories)` — Layer A approved **and** Layer B approved, read live every time. |

## Status rules

Layer A: `pending_verification → approved → suspended ⇄ approved`; any of these →
`blacklisted` (final). Layer B: `invited → pending_approval → approved`, with
`info_requested`, `rejected`, `suspended`, `inactive`; a rejected or inactive relationship
can be re-invited. A buyer cannot approve a vendor GoXL has not verified.

## Privacy and security (database-enforced, forced RLS)

- A buyer sees only its own relationships and history; never another buyer's.
- A buyer sees a vendor's full profile only once a relationship exists; before that, only
  the directory card (name, GSTIN, city, state, kind, type, categories, Layer A status —
  D12). Name/category search lists only verified vendors; exact GSTIN lookup also finds
  pending ones; suspended and blacklisted vendors never appear (BR-103).
- A vendor sees only its own relationships (buyer name, status, buyer's categories and
  payment terms, last reason) — not the buyer's vendor code.
- The vendor can change a relationship only through `vendors_respond()` (accept, decline,
  respond). Verification status and identity fields can be changed only by the platform
  (trigger), whatever the calling code does.
- The platform never sees buyer relationships (BR-104).
- Histories are append-only; every change is also in the audit log. Buyer-side changes
  publish `vendors.relationship_status_changed.v1` to the outbox.

## Not yet built (next steps, in order)

1. Documents (GST certificate, PAN, cancelled cheque, certificates) — needs the
   `documents` platform module (Ayush, A1).
2. Bank accounts — encrypted at rest, visible only to finance users of buyers with an
   approved relationship, every read audited.
3. Vendor dashboard and RFQ inbox / quotation submission — needs `rfq` and `quotations`
   (Ayush) and contract X2.
4. Real GSTIN/PAN verification integration (BR-002, D22) — today the Platform
   Administrator verifies manually; nothing is marked "verified" automatically.

## Open questions (not decided; current behaviour in brackets)

| # | Question | Current behaviour |
|---|---|---|
| V1 | Can a blacklisted vendor ever be reinstated? | No |
| V2 | Should GoXL be able to send a pending vendor back for corrections (instead of only approve or blacklist)? | Not available |
| V3 | Should a buyer see the vendor's contact details while the invitation is still unanswered? | Yes — the buyer already knows the GSTIN |
| V4 | Can a vendor apply to a buyer by itself (D11 "both")? Needs a way to find buyers. | Buyer invites only |
| V5 | Shared category list with Material / Service Masters (BRG-O2) | Free lower-case labels |
| V6 | Which procurement roles see and invite vendors by default (permission-gap D-15) | Deny; Super Admin delegates |
| V7 | Several users per vendor company (vendor admin vs staff) | One registrant per vendor |
