# Phase 0 discovery report

Status: **partial — blocked on the prototype source.** No application code has been written.

## 1. What was inspected

| Source | What it is | Used for |
|---|---|---|
| Claude Code Implementation Plan (PDF, v1.0) | Build plan: phases, module template, target structure | Scope and rules |
| Testing Manager Playbook (PDF, v1.0) | E2E scenarios, security tests, release gates | Acceptance criteria |
| Procurement Suite user journey and screen map (PDF, 33 pages) | Stage-by-stage journey, roles, approval ladders, 22 screen specs | Feature inventory |
| Procurement Suite Screen Flow (HTML) | A clickable walkthrough with 40 embedded screenshots of the reference app | Visual baseline (`docs/reference/screens/`) |
| Git repository | Empty: no commits, no branches | — |

**Not available:** the reference app itself (the HTML prototype whose sidebar footer reads
"Prototype · simulated data / Reset demo data"). The Screen Flow HTML is a slideshow *about*
that app, not the app. Everything below is derived from documents and 1200×750 screenshots,
not from running code.

Consequences of working without the source:

- No repo map, package scripts, data model or simulated-service inventory can be produced.
- Colour tokens, spacing, breakpoints and component markup cannot be extracted, so the
  plan's "preserve the frontend, do not rewrite from scratch" rule cannot be met yet.
- No 390×844 mobile baseline exists; the screenshots are desktop only.
- Eleven screens have a name but no screenshot and no spec (section 3).

## 2. Product summary

A procurement suite for project-based buyers (EPC, civil, manufacturer capex, general
contractor) and their vendors. Six stages: register → company details → project setup →
material request → RFQ to PO → deliver and pay. AI assists at five points: tender/CAPEX
review, procure-now nudges, vendor matching, quote comparison, invoice checks (3-way match
and GST).

Thirteen designations: Super Admin, CEO, Project Manager, Engineering Head, Engineering
Officer, Engineer-in-charge, Department Head, Procurement Manager, Procurement Officer,
Accounts/Finance, Store Manager, Store In-charge, Vendor.

Status lifecycles:

- Requisition: Draft → Awaiting Approval → Submitted (Rejected / Clarification interrupt)
- Sourcing: RFQ Issued → Quotes Received → Negotiation → Pending Approval
- Order: PO Issued → Acknowledged → Part Delivered → Delivered
- Invoice: Submitted → Verified or Mismatch → Approved → Paid (GST hold blocks approval)
- Vendor: Pending Verification → Approved → Suspended / Blacklisted
- RFQ: Pending Release → Open → Closed / Awarded

## 3. Screen inventory and module mapping

Sidebar groups come from the plan and the screenshots. The sidebar is cut off below
"Bulk Orders & Call-offs" in every screenshot, so group placement of rows marked † is inferred.
The journey document says the reference has 33 screens; 34 names appear across the documents
(including Sign in), so one of them is probably a tab rather than a screen.

Evidence: **S** = screenshot and spec, **N** = name only.

| Group | Screen | Evidence | Target module(s) | Simulated in reference |
|---|---|---|---|---|
| — | Sign in | S | identity, auth | Demo-type picker, one-click demo logins |
| Overview | CEO Summary | N | analytics | unknown |
| Overview | Dashboard (role-specific) | N | analytics | unknown |
| Overview | Department Views | S | projects, budgets, requisitions (read model) | — |
| Plan & Request | Tender & Project Plan ("Capex Approval and Plan" for manufacturers) | S | planning, documents, ai_gateway | PDF clause/BOQ extraction |
| Plan & Request | AI Procurement Planner | S | planning, notifications, ai_gateway | AI scan |
| Plan & Request | Projects & Budget | N | projects, budgets | unknown |
| Plan & Request | Material Master | S | materials | — |
| Plan & Request | Service Master | S | materials (services) — *not in plan* | — |
| Plan & Request | Material Requisitions | S | requisitions, approvals | — |
| Source | Vendor Management | S | vendors | GST / PAN / bank verification |
| Source | RFQ Management | S | rfq, vendors, ai_gateway | "Simulate vendor responses" |
| Source | AI Quotation Comparison | S | quotations, comparison, ai_gateway | AI analysis; market rate |
| Source | Market Rate Intelligence | N | market_intelligence | market rates |
| Source | Negotiation & Auction | S | negotiation | vendor bids |
| Approve & Buy | Approval Workflow | S | approvals, workflow_engine | — |
| Approve & Buy | Bulk Orders & Call-offs | N | bulk_orders | unknown |
| Approve & Buy † | POs, Delivery & Invoices | S | purchase_orders, delivery, grn, invoices | 3-way match labelled simulated |
| Approve & Buy † | Receive Material (Challan & GRN) | S | delivery, grn, inventory | — |
| Approve & Buy † | Service Orders (RA bills) | N | *not in plan* | unknown |
| Approve & Buy † | GST Verification | S | gst | GSTN feed |
| Approve & Buy † | Bills & Payables | S | payables | — |
| Approve & Buy † | Party Ledger & Payments | S | payables — *ledger, TDS, retention, bank match not in plan* | bank statement match unknown |
| Approve & Buy † | Inventory & Assets | N | inventory, assets | unknown |
| Insights | Analytics & Reports | N | analytics | unknown |
| Insights | Past Data & Forecast | N | forecasting | unknown |
| Insights | Notification Center | N | notifications | unknown |
| Insights | AI Procurement Assistant ("Ask AI" button) | N | ai_assistant | unknown |
| Super Admin | Company Registration & Org Chart | S | organizations, tenancy — *onboarding wizard not in plan* | — |
| Super Admin | Organisation Setup & Rules | S | admin_config, entitlements | — |
| Super Admin | Project & CAPEX Setup | S | projects, budgets, documents | tender extraction |
| Super Admin | Project Teams | S | projects, rbac | — |
| Super Admin | Users & Access Control | S | identity, rbac | — |
| Super Admin | Approval Workflow Setup | S | workflow_engine, admin_config | — |
| Vendor side | Vendor Portal (8 tabs) | S | vendor_portal | — |

### Gaps between the plan's module list and the reference

The plan's target structure has no home for these, all of which the reference shows:

1. **Services and service orders** — Service Master, service requisitions, Service Orders,
   service GRN, contractor running-account (RA) bills.
2. **Party ledger** — running balances, advances, TDS, retention, UTR, bank-statement matching.
3. **Company onboarding** — size-based wizard that seeds org chart, approval flow and rules.
4. **Small store items / site purchases** — a third requisition type, and site purchases up
   to ₹50,000 by challan and bill.
5. **Business-model variants** — EPC, civil, manufacturer, general contractor rename screens
   and switch modules on or off. This overlaps with, but is not the same as, per-customer
   entitlements.

## 4. Rules captured from the reference

- **Three approval ladders**, each by value band, each editable per company and per project
  (up to 8 bands, limits must rise): requisition, vendor award / PO, payment.
- A requester's own role is skipped in the chain. Changes apply to new requests only.
- **RFQ release:** a Manager releases at once; an Officer's RFQ waits as Pending Release.
  At least two vendors per RFQ.
- **Minimum quotations** before award (2 or 3 by preset); fewer needs written justification.
  A reason is mandatory when the award is not to L1.
- **Quotes are sealed**; revision only inside a negotiation round. One round at a time.
- **Stock guard:** requisition when stock covers the need requires justification; warns or
  blocks by preset.
- **3-way match tolerance** ±1%, ±2% or ±5% by preset; mismatch holds the invoice until
  verified or overridden with a comment.
- **GST hold** blocks payment approval. Duplicate challan number per PO is refused.
- Final order approval auto-generates the PO. LD exposure shown at 0.5% a week, capped at 5%.
- AI comparison weighting shown on screen: price 50, delivery 15, technical compliance 15,
  payment terms 10, vendor performance 10; non-compliant bids excluded.

## 5. Inconsistencies found

| # | Issue | Where |
|---|---|---|
| 1 | **Product name.** The plan and playbook call the product "Meridian Procurement". The journey document says the product is "Go Procurement Suite, a GoXL product" and Meridian is the example buyer company. The reference sidebar is branded "Meridian Procurement Suite". | all documents |
| 2 | **Company sizes.** The registration wizard offers three sizes (small, medium, large); Organisation Setup offers four presets (simple, small, mid-size, large). | screens 02a, 03 |
| 3 | **Approval values.** The journey document's approval table and the values on the wizard and preset screenshots do not obviously agree (for example the "Small" threshold reads ₹1 L in one place and ₹5 L in another; they may be different ladders). Needs the source to settle. | journey PDF p2–3, screens 02a, 03 |
| 4 | **Stage names** differ between the journey diagram and the Screen Flow HTML. | cosmetic |
| 5 | **Truncated prompts.** Plan §11 and playbook §11 are cut off after one line. | PDFs |
| 6 | **PRD missing.** The plan cites "PRD release gates"; no PRD was supplied. | plan §4 |
| 7 | **Journey PDF is missing 8 screenshots** (screens 18–22). They are present in the HTML and are now in `docs/reference/screens/`. | journey PDF p31–33 |

## 6. Risks

| Severity | Risk |
|---|---|
| High | **Prototype source missing.** Rebuilding the UI from screenshots contradicts the plan and will drift visually. |
| High | **Tenancy model undecided.** Whether vendors are per-buyer or shared across buyers changes the data model, isolation tests (playbook §5) and the vendor portal. |
| High | **Passwords.** The reference shows each user's password in plain text to the Super Admin and uses a "Login as" role switcher. Neither can exist in production; both are demo credentials the plan forbids. The sign-in and access-control screenshots in `docs/reference/screens/` show these demo passwords. |
| High | **Every external integration is simulated** — GSTN / GSTR-2B, GSTIN and PAN verification, bank statements, e-mail delivery, market rates, AI extraction. Each needs a provider decision, cost and fallback. |
| Medium | **Scope.** About 34 screens and 30-plus modules, 11 of them with no specification. |
| Medium | **Two configuration axes** (business model and customer package) must compose with size presets without a combinatorial test burden. |
| Medium | **Financial correctness.** Landed cost, GST (IGST vs CGST+SGST), TDS, retention, advances and partial receipts need deterministic, tested arithmetic kept outside any LLM. |
| Low | Prototype defects to avoid copying: a right labelled "undefined" on Access Control and Approval settings; "Chart library not loaded (offline)" on AI Quotation Comparison. |

## 7. Decisions needed before Phase 1

From the journey document (unanswered there):

1. **Sign-up:** do buyers and vendors register themselves, or does the owner register each company?
2. **Vendor directory:** one list per buyer, or shared across all buyers on the platform?
3. **Approval values:** the reference defaults, or your own bands?
4. **Payments:** record payments only (mode, bank, UTR, statement match), or also initiate bank payments?

Additional:

5. **Product name** in the UI: Meridian or Go Procurement Suite?
6. **Stack.** The plan implies a web frontend plus a Python API (pytest, alembic) but says to
   keep the existing frontend stack — which is unknown until the source arrives.
7. **Hosting and database** for the SaaS and customer-hosted profiles.
8. **AI provider** and which integrations are in scope for the first pilot.

## 8. Recommended next step

Supply the reference app source. Then complete Phase 0 properly: repo map, route and
component inventory, token extraction, simulated-service list, desktop and mobile visual
baselines, and the missing 11 screens — and bring this report to the approval gate.
