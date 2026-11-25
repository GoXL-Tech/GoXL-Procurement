# Module specification — `vendors` (optional)

Owner: Aarya (Workstream B) · Consumers: rfq, quotations, purchase_orders (contract X1),
payables, vendor_portal · Design: ADR-0016 (each company checks and approves its own
vendors), with the vendor profile and per-company relationships of ADR-0004.

## Built

| Area | What it does |
|---|---|
| Vendor self-registration | `POST /vendors/register` with an OTP signup ticket. Name, GSTIN and at least one category required (BR-101); GSTIN/PAN format and PAN-in-GSTIN checked; one vendor account per GSTIN (BR-105). Creates the vendor organisation, its profile and the registrant with the Vendor role, all or nothing. |
| Vendor's own profile | `GET/PATCH /vendors/me/profile` — contact, address, kind, type, categories, payment terms, certificate names. Legal name, GSTIN and PAN cannot be edited (D15). |
| Directory | `/vendors/directory`: a minimal card (name, GSTIN, city, state, kind, type, categories — D12) for any registered vendor, by name, category or GSTIN. |
| Relationships | The company invites by GSTIN or id; the vendor accepts or declines; per-company vendor code (unique per company), categories and payment terms. Counts for screen 06 at `/vendors/relationships/summary`. |
| Two-step approval | Step 1 check and step 2 final approval, both by the company (below). |
| Documents | The vendor uploads GST certificate, PAN, cancelled cheques (one per bank account), certificates and other files once; each company accepts or rejects each for itself. |
| Bank accounts | Encrypted account numbers; each company verifies each account for itself after accepting its cheque; finance sees only accounts its company verified. |
| Vendor dashboard | `GET /vendors/me/dashboard`: status with each company and an action-required list. |
| Eligibility (X1) | `vendors.public.is_eligible` / `eligible_vendors` — the company has approved the vendor; read live every time. `payment_account` — the primary account this company verified, or `None` (hold). |

## Two-step approval (ADR-0016)

```
invited --vendor accepts--> pending_check --step 1: mark checked--> pending_approval --step 2: approve--> approved
                               |   ^                                    |
                               |   +----- vendor answers ------- info_requested <--+
                               +--> rejected                          rejected / suspended <-> approved
```

| Step | Permission (default holder) | Actions |
|---|---|---|
| 1 — check | `vendors.relationship.check` (Super Admin; delegable) | accept / reject each document; verify / reject each bank account; mark checked (needs this company's acceptance of a current GST certificate and PAN card — D14); ask for information; reject |
| 2 — final approval | `vendors.relationship.approve` (Super Admin) | approve; ask for information; reject; suspend; reinstate; deactivate |

A vendor's answer to any question returns it to step 1. Each company's decisions are its
own: one company's acceptance, rejection or suspension has no effect on another company.

## Who sees what (database-enforced, forced RLS)

| | Vendor (own) | Company | GoXL platform |
|---|---|---|---|
| Profile | all | full profile once related; directory card otherwise | nothing |
| Relationships, history | its own (not the company's vendor code) | its own only | nothing |
| Documents | all, with each company's review | current documents once the vendor has accepted; cheques only for checkers and finance | nothing |
| Bank accounts | masked, with each company's check | checker: masked active accounts + fraud signal (same account used by another of *this company's* vendors); finance (`vendors.bank.view`): accounts this company verified, of an approved vendor; full number only on request with a reason, audited | nothing |

Every change is in an append-only history or the audit log; files open only through
five-minute, per-person links; company-side status changes publish
`vendors.relationship_status_changed.v1`.

## Not yet built
1. RFQ inbox / quotation submission and the dashboard's procurement counts — need `rfq`
   and `quotations` (Ayush) and contract X2.
2. Automatic GSTIN/PAN verification integration (BR-002, D22).

## Open questions (current behaviour in brackets)

| # | Question | Current behaviour |
|---|---|---|
| V3 | Should a company see the vendor's contact details while the invitation is unanswered? | Yes — the company already knows the GSTIN |
| V4 | Can a vendor apply to a company by itself (D11 "both")? | Company invites only |
| V5 | Shared category list with Material / Service Masters (BRG-O2) | Free lower-case labels |
| V6 | Which roles check vendors by default (step 1) | Super Admin only; delegable |
| V7 | Several users per vendor company | One registrant per vendor |
| V8 | Should a bank-account change send the vendor back to step 1? | No — only the new account waits for each company's check |
| V9 | Can a company pay a vendor it has suspended, for goods already delivered? | No bank details unless approved |
| V10 | Should an expired certificate (e.g. ISO) affect approval? | Shown as expired; only GST/PAN are required |
| V12 | Must the step-1 checker and the step-2 approver be different people (four-eyes)? | Not enforced, so a one-person company is not blocked |
