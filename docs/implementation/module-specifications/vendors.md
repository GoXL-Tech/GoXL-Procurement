# Module specification — `vendors` (optional)

Owner: Aarya (Workstream B) · Consumers: rfq, quotations, purchase_orders (contract X1),
payables, vendor_portal · Status: **steps 1–4 built** — registration, global
verification, buyer relationships, eligibility, bank accounts, compliance documents,
vendor dashboard. ADR-0004 is the design.

## Built in step 1

| Area | What it does |
|---|---|
| Vendor self-registration | `POST /vendors/register` with an OTP signup ticket. Name, GSTIN and at least one category required (BR-101); GSTIN/PAN format and PAN-in-GSTIN checked; one vendor per GSTIN (BR-105). Creates the vendor organisation, its global profile, the registrant with the Vendor role. All or nothing. |
| Vendor's own profile | `GET/PATCH /vendors/me/profile` — contact, address, kind, type, categories, payment terms, certificate names. Legal name, GSTIN and PAN are not editable (D15 needs the documents flow). `GET /vendors/me/verification` shows status and history. |
| Layer A (GoXL) | `/platform/vendors` list and detail; `approve`, `suspend`, `reinstate`, `blacklist` (reason required for suspend/blacklist). First approval activates the vendor organisation. |
| Layer B (each buyer) | Directory search (`/vendors/directory`), invite by GSTIN or id, vendor accepts/declines, buyer `approve`, `reject`, `request_info`, `suspend`, `reinstate`, `deactivate`; vendor answers info requests. Buyer-side vendor code (unique per buyer), categories and payment terms. Counts for screen 06 at `/vendors/relationships/summary`. |
| Eligibility (X1) | `vendors.public.is_eligible(db, buyer, vendor)` and `eligible_vendors(db, buyer, categories)` — Layer A approved **and** Layer B approved, read live every time. |

## Bank accounts (step 2)

| Who | Can |
|---|---|
| Vendor | add accounts (holder, bank, branch, IFSC, type, number); mark primary; deactivate. Sees only the last four digits. Details can never be edited — a changed account is a new one. |
| GoXL (`vendors.verify`) | list accounts with a fraud signal ("same account used by N other vendors"); see the full number with a reason (audited); verify or reject (reason) a pending account. |
| Buyer finance (`vendors.bank.view`, default Accounts / Finance only) | list the *verified* accounts of a vendor this buyer has **approved**, masked; see the full number with a reason (audited, `Cache-Control: no-store`). |
| payables (later) | `vendors.public.payment_account(...)` — the verified primary account or `None` (hold the payment); audited. |

Storage: the number is encrypted with AES-256-GCM (`app/core/crypto.py`), key from
`GOXL_DATA_ENCRYPTION_KEYS` (outside the database, rotation supported, development key
refused in production); the ciphertext is bound to its row. Only the last four digits and a
keyed fingerprint (for duplicate and fraud checks) are stored besides it.

D15 as implemented: a new or changed bank account starts pending and is never used for
payment until GoXL verifies it. The vendor's overall verification is **not** reset by a
bank change (see V8).

## Compliance documents (step 3)

Files are stored by the `documents` platform module (owner `vendors`); `vendor_documents`
records the type and GoXL's review.

| Who | Can |
|---|---|
| Vendor | upload GST certificate, PAN card, cancelled cheque (per bank account), certificates (name, optional expiry) and other files; a new GST/PAN/cheque supersedes the old one; withdraw a pending or rejected one; open its own files |
| GoXL (`vendors.verify`) | list and open a vendor's files; accept, or reject with a reason, each pending one |
| Buyer (`vendors.view`) | once the vendor has accepted the invitation: list and open *accepted* documents — never cheques |

D14 (proposed default, now applied): GoXL can approve a vendor only with an accepted,
unexpired GST certificate and PAN card, and can verify a bank account only with an accepted
cancelled cheque for that account. Every file is opened through a five-minute link bound
to the person who asked for it; every link and download is audited.

## Vendor dashboard (step 4)

`GET /vendors/me/dashboard` (screen 14) returns the vendor's name, GSTIN and city; GoXL
verification status; buyer counts (approved, awaiting approval, invitations, info
requested, suspended); bank-account and document counts; and an **action-required** list
(upload GST/PAN, rejected or expired documents, invitations, buyers' questions, missing
bank account or cheque, rejected bank account, suspension). The screen's RFQ, quotation,
negotiation, PO, delivery, invoice and rating counts come from modules not built yet:
they are `null` and listed in `not_available_yet`, never shown as zero.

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

1. RFQ inbox / quotation submission and the dashboard's procurement counts — need `rfq`
   and `quotations` (Ayush) and contract X2.
2. Real GSTIN/PAN verification integration (BR-002, D22) — today the Platform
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
| V8 | Should a bank-account change also send the whole vendor back to "pending verification" (D15 wording), making it unusable for RFQs until re-checked? | No — only the new account is held; RFQs continue |
| V9 | Can a buyer pay a vendor whose relationship or GoXL status is suspended (for goods already delivered)? | No bank details are shown unless the relationship is approved |
| V10 | Should an expired certificate (e.g. ISO) affect eligibility, or only be shown as expired? | Shown as expired; only GST/PAN are required |
| V11 | Should buyers see documents while the relationship is only "invited"? | No — only after the vendor accepts |
