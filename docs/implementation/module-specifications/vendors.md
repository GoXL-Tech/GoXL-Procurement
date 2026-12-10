# Module specification — `vendors` (optional)

Owner: Aarya · Consumers: rfq, quotations, purchase_orders (contract X1),
payables, vendor_portal · Design: ADR-0016 (each company checks and approves its own
vendors), with the vendor profile and per-company relationships of ADR-0004.

## Built

| Area | What it does |
|---|---|
| Vendor self-registration | `POST /vendors/register` with an OTP signup ticket. Name, GSTIN and at least one category required (BR-101); GSTIN/PAN format and PAN-in-GSTIN checked; one vendor account per GSTIN (BR-105). Creates the vendor organisation, its profile and the registrant with the Vendor role, all or nothing. |
| Company adds a vendor | `POST /vendors/relationships/add-vendor` (`vendors.manage`, JM p.13 "Register vendor"): the company fills in the vendor form. A vendor already registered (same GSTIN) is just invited. Otherwise an unclaimed vendor account is created and a seven-day claim link (set password) is emailed to the contact email — never shown to the company. The vendor is *claimed* once it signs in and opens its portal; until then the adding company may resend the link (`…/resend-claim`). |
| Categories | The fixed categories of JM p.14 — 15 product and 12 service / work categories — stored as codes (`GET /vendors/categories`); names or codes accepted in any case. A company's own categories for a vendor are any of the 27. |
| Vendor team | The registrant (or claimant) is the **Vendor Admin** (`vendors.team.manage`). It adds colleagues (`POST /vendors/me/team`: they get a seven-day set-password email), lists them, and disables / re-enables them (disabling signs them out at once; nobody can disable themselves). Every vendor user works in the Vendor Portal; only Vendor Admins manage the team, and an admin may add another admin. |
| Vendor applies to a company | `POST /vendors/me/applications` with the company's GSTIN (no browsing of companies; only active buyer companies are found). Status `applied`; the company (`vendors.manage`) accepts it into the two steps (`…/application/accept_application` → `pending_check`) or declines with a reason (→ `rejected`). The vendor may withdraw while `applied`, and may not re-apply after a decline or blacklist (the company can still invite). At most 20 open applications per vendor. |
| Vendor's own profile | `GET/PATCH /vendors/me/profile` — contact, address, kind, type, categories, payment terms, certificate names, operating areas, past experience and delivery mode. Legal name, GSTIN and PAN cannot be edited (D15). |
| Kinds and profile extras (ven_0008, from the prototype) | Kinds: material supplier, service provider, **contractor** (works), both. *Operating areas*: states / union territories from a fixed list of 36 (any case; "and" = "&"). *Past project experience*: free text, at most 2000 characters. *Delivery mode*: own fleet, logistics partners, ex-works, own fleet + rail siding. All optional; set at sign-up, by the company when it adds a vendor, or later by the vendor. `GET /vendors/form-options` (no sign-in, no customer data) lists every fixed choice of the form. |
| Vendor since (per company) | The year this company started working with the vendor. Shown as the year of approval unless the company sets it (`PATCH …/relationships/{id}` `vendor_since`, 1950 – this year) for vendors it worked with before the system; empty while never approved. `vendor_since_set` on the detail tells the two apart. |
| Directory | `/vendors/directory`: a minimal card (name, GSTIN, city, state, kind, type, categories — D12) for any registered vendor, by name, category or GSTIN. |
| Relationships | The company invites by GSTIN or id; the vendor accepts or declines; per-company vendor code (unique per company), categories and payment terms. |
| Vendor Management table | `GET /vendors/relationships` filtered by status, kind (`both` also appears under material supplier and service provider; contractor is exact), category, state (where the vendor is based), `serves_state` (based there or lists it as an operating area) and a search over name, city, GSTIN and vendor code (JM p.13). Columns performance score, on-time % and orders are null until POs and deliveries exist. `…/summary` gives the four reference boxes (registered, approved, pending verification, suspended or blacklisted) and the detail behind them. |
| Blacklist | `…/{id}/blacklist` (approver, reason required): final for that company — no reinstatement, no new invitation. Other companies are not affected. |
| Two-step approval | Step 1 check and step 2 final approval, both by the company (below). |
| Documents | The vendor uploads GST certificate, PAN, cancelled cheques (one per bank account), certificates and other files once; each company accepts or rejects each for itself. |
| Bank accounts | Encrypted account numbers; each company verifies each account for itself after accepting its cheque; finance sees only accounts its company verified. |
| GSTIN / PAN check | At registration (self-service or added by a company) a GSTIN with a wrong check digit, an unknown state code or an unknown PAN holder type is refused as a typing mistake. A check then runs automatically and can be re-run by the vendor (`/vendors/me/tax-check`) or by a company's checker (`/vendors/relationships/{id}/tax-check`). Every result is kept with its provider and a "simulated" flag; the latest is on the relationship detail. Outcome `verified` only from a real provider (registration active, name matches); a real `problem` (cancelled, suspended, not found, name differs, or a wrong number) blocks step 1. Simulated results never verify and never block. Provider setting `GOXL_TAX_IDENTITY_PROVIDER`: `simulated` (development only, refused in production) or `none` (manual review, D22 default). |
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
2. A real GST data provider (GSP / API) adapter for the GSTIN / PAN check — the port and the
   offline checks are built; the provider is not chosen yet (D22).

## Decided (Aarya, 25 Nov 2026)
- Add the contractor (works) vendor kind and keep `both`.
- Every vendor user has the same Vendor rights; only Vendor Admins manage the team.
- Vendor applications are always allowed; the company declines (or blacklists) the ones it
  does not want.

## Founder decisions (10 Dec 2026) — built

| # | Decision | What the system does |
|---|---|---|
| V6 | The Procurement Manager checks new vendors by default. | `vendors.relationship.check` is a default of the Procurement Manager (access `acc_0021`), besides the Super Admin. The company can still give or take it on the Access screen. |
| V12 | The checker and the approver must be different people. | Step 2 (`approve`) is refused (409) for the person who did step 1 (`checked_by`), the Super Admin included. A vendor sent back and checked again by someone else can be approved by the first checker. |
| V13 | Only the Super Admin can take a vendor off the blacklist, with a justification. | `POST /vendors/relationships/{id}/remove_blacklist` with `reason` (at least 10 characters); anyone else gets 403. The vendor becomes `inactive`; the company invites it again and it goes through both steps afresh. The justification is in the vendor's history and the audit log. |
| V10 | Certificate expiry alerts one month before, at two levels. | Every current document with an expiry date (GST certificate, PAN card, ISO and other certificates) within 30 days, or already expired: the vendor's team sees its own in `GET /vendors/me/expiring-documents`; the company sees its vendors' in `GET /vendors/expiring-documents`. The company chooses who is alerted — roles and / or named people — with `GET / PUT /vendors/alert-settings` (default: Procurement Manager; `vendors.manage` to change, audited; table `vendor_alert_settings`). The reminders are offered to the Notification Center as the event `vendor_doc_expiry` (weekly until 7 days before, then daily; high priority in the last 7 days): to the vendor's team in the vendor's own account, and to the chosen managers in the company. **Waiting on Savitri:** the Notification Center has to list `vendor_doc_expiry` ("Vendor certificate expiry") among its reminder events; until then nothing is sent and both lists work. |
| V9 | Paying a suspended vendor: the company handles it. | Nothing to build. |

## Open questions (current behaviour in brackets)

| # | Question | Current behaviour |
|---|---|---|
| V3 | Should a company see the vendor's contact details while the invitation is unanswered? | Yes — the company already knows the GSTIN |
| V5 | Shared category list with Material / Service Masters (BRG-O2) | 15 product + 12 service categories fixed (JM p.14) |
| V14 | A company adds a vendor with a wrong contact email: the GSTIN is then taken by an account nobody can claim. Who fixes it? | The adding company can resend the link to the same email only |
| V8 | Should a bank-account change send the vendor back to step 1? | No — only the new account waits for each company's check |
