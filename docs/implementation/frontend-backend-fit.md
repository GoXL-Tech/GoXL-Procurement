# Prototype ↔ back end: fit check

Status: 25 Nov 2026. Compares the front-end prototype
(`frontend/prototype/meridian-procurement-suite.html`) with the back end as built on
`main` plus branch `claude/aarya-vendor-team-and-applications`.

## Not connected yet (decision, Aarya, 25 Nov 2026)

The front end and the back end are built **separately**. The prototype is used only as the
reference for which features and screens the back end must support. Nothing is connected
until every back-end component and service it needs has been built and the team is sure
of it.

The prototype keeps all data in the browser (`DB.data`, `localStorage`) and has no server
calls; its own comment says "Replace DB.load/save with REST calls … later" (L438). When the
time comes, it is connected by replacing `DB` reads and writes, screen by screen, with
calls to the back end (`/api/v1/...`).

Technical points for that later work:
- **Same site.** Serve the front end from the same domain as the API. Sign-in uses an
  HttpOnly cookie, and every change request must send the header `X-Goxl-Csrf: 1`.
  A different domain would need CORS settings, which are not configured.
- **Identifiers.** The back end uses UUIDs. The prototype's readable codes (V001,
  RFQ-2026-0001, PO numbers) become display fields.
- **Money** is whole paise in the API, not rupees with decimals.
- **The vendor list is paged and filtered by the server.** The prototype loads all
  250 vendors in the browser.
- **What to show.** The prototype decides menus from `PERM` and `ACT`. The real front
  end should use `GET /api/v1/auth/session`, the user's permissions, and
  `GET /api/v1/me/capabilities` (licensed modules).

## Screen by screen

Legend:
- **Ready**: the back end covers the screen.
- **Partly**: some of it exists.
- **Not built**: no back end yet.

Owner: the three-person screen split of **26 Nov 2026**
(`docs/implementation/team-task-split.pdf`, ADR-0017). **Later** = one of the 4 hardest
screens, kept for whoever is free. This replaces the A / B workstream letters used before.

| # | Screen (menu group) | Owner | Back end | Notes |
|---|---|---|---|---|
| 1 | Sign in | Ayush | Partly | Login, logout, session and password reset exist. The prototype signs in with a **user ID**; ours uses email or phone. The list of demo accounts and passwords must be removed. |
| 2 | Dashboard (Overview) | Ayush | Not built | Needs requisitions, RFQs, POs, invoices. |
| 3 | CEO Summary (Overview) | Ayush | Not built | Read-only roll-up of other modules. |
| 4 | Department Views (Overview) | Ayush | **Mostly** | Everything the screen shows that can be known is served: departments, heads and CAPEX shares (`GET /projects/{id}/departments`), the **CAPEX allocation in rupees** (`GET /capex/projects/{id}/plan`), requisition counts per department (`GET /requisitions/summary`) and one department's requisitions (`GET /requisitions?department_id=`). Three things are **blocked on modules nobody has built**: *committed so far* (purchase orders), *expected deliveries* (goods receipts) and *the project's stores* (now built by Aarya — `inventory.public.stores_of`, O-6 settled 5 Dec; not yet read here). They are left out rather than shown as zero. |
| 5 | Tender & Project Plan (Plan & Request) | Ayush | Not built | `documents` storage exists for the tender files. |
| 6 | AI Procurement Planner (Plan & Request) | Later | Not built | |
| 7 | Projects & Budget (Plan & Request) | Ayush | **Mostly** | The project, its contract value, status and departments (`GET /projects`), **tender value, CAPEX budget and planned saving for every project** (`GET /capex/plans`), and requisition counts and values per project (`GET /requisitions/summary`). *Committed* and *actual* need purchase orders and invoices, which do not exist. The screen has no screenshot or written spec in the sources (evidence **N** in the inventory), so what else it shows is not known. |
| 8 | Material Master (Plan & Request) | Savitri | Not built | The 15 categories already match the vendor categories. |
| 9 | Service Master (Plan & Request) | Savitri | Not built | The 12 service categories match. |
| 10 | Material Requisitions (Plan & Request) | Ayush | **Ready** | Built 4 Dec: all three kinds (material, **service / work**, small store), the approved-quantity check, submit for approval, withdraw, the decision arriving back through the relay, **bulk CSV / Excel upload** (all or nothing, creates drafts) and **drawings and specifications**. Reminders come from `workflow`, which owns the approval. The only thing left is the **stock guard**, which needs Inventory & Assets — nobody has built it, and nothing here pretends to check stock. |
| 11 | **Vendor Management** (Source) | Aarya | **Ready** | Table, filters, four count boxes, register vendor, documents, bank and status actions all exist. See the differences below. |
| 12 | RFQ Management (Source) | Ayush | **Mostly** | Built 4 Dec: the requisition queue, the counts, creating an RFQ from an approved requisition with at least two **approved** vendors (re-checked at release), the founder's release rule (Manager releases, Officer hands over), deadlines, suggested vendors with a reason, chase and close. Missing: the **quotes themselves** (`quotations` + Vendor Portal, X2), **AI vendor ranking** (needs `ai_gateway` and performance data nobody stores), the **Final approval tab** (needs purchase orders) and delivering the invitation by e-mail (the portal inbox and notice are built: `vendor_portal`). |
| 13 | AI Quotation Comparison (Source) | Ayush | Not built | |
| 14 | Market Rate Intelligence (Source) | Later | Not built | No data source chosen. |
| 15 | Negotiation & Auction (Source) | Later | Not built | |
| 16 | Approval Workflow (Approve & Buy) | Aarya | **Mostly** | The engine is built (30 Nov): inbox, summary, list, detail with steps and history, approve / reject / clarify, resubmit, withdraw, holds. It has nothing to approve yet until requisitions, POs and bills exist. |
| 17 | Bulk Orders & Call-offs (Approve & Buy) | Aarya | Not built | |
| 18 | Bills & Payables (Approve & Buy) | Aarya | **Mostly** | Built 4 Dec (`payables`): legacy bills and import, bills from service orders, request payment through the payment ladder, ageing, reminders. Bills from purchase invoices and the accrued liability wait for POs and goods receipts. |
| 19 | Service Orders (Approve & Buy) | Aarya | **Ready** | Built 3–4 Dec (`service_orders`): orders from Service Master lines, RA bills on certified quantity, certify / approve, invoice, payment, retention and closing. |
| 20 | Party Ledger & Payments (Approve & Buy) | Aarya | **Mostly** | Built 1–2 Dec (`payables`): vendor ledger, opening balances, payments with UTR, bank statement matching, vendor statement. TDS, retention and payments against PO bills wait for purchase orders. |
| 21 | GST Verification (Approve & Buy) | Aarya | **Partly** | Part 1 built 4 Dec: GSTR-2B upload, matching, holds and manual reconcile. Part 2 (vendor filing requests, GST portal sync) needs a GSP. This is GSTR-1, 3B and 2B reconciliation for invoices, different from our sign-up GSTIN / PAN check. |
| 22 | Inventory & Assets (Approve & Buy) | Aarya | **Mostly** | Part 1 built 5 Dec (`inventory`): stores and sites, stock with issue / return / transfer / count and its ledger, fixed assets with the project's depreciation policy, reusable material, Overview, Reports and bulk upload (stock, assets, reusable). Missing: the **over-procurement check** (needs open requisitions from Material Requisitions), **site purchases**, and receipts from goods receipts (the door is ready). |
| 23 | POs, Delivery & Invoices (Approve & Buy) | Ayush (POs) + Aarya | Not built | Purchase orders are Ayush's half; delivery, GRN and invoices are Aarya's half of the same screen. Aarya's half reads Ayush's purchase order. |
| 24 | Receive Material (Approve & Buy) | Aarya | Not built | |
| 25 | Analytics & Reports (Insights) | Aarya | Partly | The audit log is recorded, but there is no endpoint yet to read it. Reports are not built. |
| 26 | Past Data & Forecast (Insights) | Aarya | **Mostly** | Built 5 Dec (`reporting`): import (file or pasted, preview, skipped rows, guessed category, remove with reason), the Analysis tab figures and charts, the AI forecast (the prototype's own method). Missing: live purchase orders in the figures and the "Live-project BOQ balance" column (need purchase orders), and the AI assistant box. |
| 27 | Notification Center (Insights) | Savitri | Not built | The email / SMS port exists (simulated). |
| 28 | AI Procurement Assistant (Insights) | Later | Not built | Uses Ayush's `ai_gateway`. Must never show a person what they are not allowed to see. |
| 29 | Company Registration & Org Chart (Super Admin) | Ayush | **Ready** | Steps 1–2 (`/register/buyer`, size suggestion) and, since 4 Dec, **step 3 the org chart**: `GET/PUT /organisation/chart`, saved whole, names required, a manager must be in the chart, loops refused by the database, links kept across an edit. The prototype's list of several companies with "Activate" is a demo device; in the real system each company is its own workspace (ADR-0003). |
| 30 | Project & CAPEX Setup (Super Admin) | Ayush | **Mostly** | Built 4 Dec: all four steps — draft, BOQ import and paste, the quantity formulator, the totals, and one atomic create of the project, its departments, the CAPEX plan and every allocation. Missing: reading the tender (needs `ai_gateway`), the setup workbook's Project and Departments sheets (**BRG-P4**), demo projects (**BRG-P5**), writing the BOQ into Material Master, and the procurement calendar. |
| 31 | Project Teams (Super Admin) | Savitri + Ayush | **Partly** | The team half is ready (30 Nov): `projects.public` publishes `team`, `assign`, `remove`, `set_departments`, and assigning a person grants the project scope the approvals read. **Sites and stores are built in Aarya's `inventory` (5 Dec, O-6 settled)**; the screen reads them through `inventory.public.stores_of(project_id)`. |
| 32 | Approval Workflow Setup (Super Admin) | Aarya | **Mostly** | Built 30 Nov: per-ladder amount bands and role chains, versioned rules with history, per-project override, and the four presets. |
| 33 | Organisation Setup & Rules (Super Admin) | Ayush | **Ready** | Presets, minimum quotes, match tolerance, GST hold and the non-L1 reason already existed. Added 4 Dec: stock guard **"off"**, the **CAPEX-justification rule**, the company **switching its own modules on and off** (`/organisation/modules`, refused while something still depends on one) and **renaming designations** (`/access/designations`, label only — rights never move). Open: which modules each preset hides is a documented gap in the sources, so applying a preset does not switch modules. |
| 34 | Users & Access Control (Super Admin) | Ayush | **Ready** | Built 30 Nov: the accounts list with roles and scopes, create a colleague with roles and scopes at once, and resend the set-password link. No password is chosen by the administrator and none is ever returned — the person sets their own through a single-use link, as the production note requires. Roles, per-person grants and denies, scopes and enable / disable already existed. **Which designations see what is still deny-by-default** (permission-gap register), which is a company-wide decision, not this screen's. |
| 35 | **Vendor Portal** (Vendor side) | Aarya | Partly | Dashboard, profile, documents, bank, team, invitations and applications are ready. RFQ inbox, its notices and dashboard boxes built 4 Dec (`/portal`); the quote form waits for `quotations`. Quotations, negotiation, POs, invoices, service orders, statement and GST filing tabs wait for those modules. |

**In numbers (30 Nov):** 35 screens. 1 ready, 8 partly or mostly (Organisation Setup, and
Approval Workflow and its Setup since the engine landed), 26 not built yet. Of the 26: 9 are Ayush's, 8 are Aarya's, 4 are Savitri's,
4 are in the later pool, and 1 is joint (Ayush builds purchase orders, Aarya builds
delivery, GRN and invoices).

Of the 6 partly built, **4 are Ayush's** (Sign in; Company Registration & Org Chart;
Organisation Setup & Rules; Users & Access Control) — these are the screens closest to
being finished, because the identity, organisations and access platform modules are
already built.

## Where the prototype and the back end disagree (decisions needed)

| # | Topic | Prototype | Back end today | Suggestion |
|---|---|---|---|---|
| 1 | Vendor kinds | Material supplier, Service provider, **Contractor (works)** (L283) | material_supplier, service_provider, **both** | Add `contractor` (works). Keep `both` only if wanted. |
| 2 | Vendor status | One status per company: Pending Verification → Approved, Suspended, Blacklisted. **Blacklisted can be reinstated** (L1859). | Invited / applied → pending_check → pending_approval → approved. Blacklist is final (V13). | The front end shows our steps. Decide whether a blacklist may be undone. |
| 3 | Who adds vendors | The Super Admin types vendors into the company's list; the vendor is not asked. | The company invites or adds; the vendor claims its account and accepts. Vendors can also apply. | Keep ours. The front end needs "Invited", "Applied" and "Claimed" states. |
| 4 | Vendor details | Operating areas, experience, delivery mode, vendor since, scores (price, delivery, quality, terms → overall, ★ rating), on-time %, orders, vendor ID V001 | Not stored. On-time % and orders are placeholders (null). The company's vendor code exists. | Add areas, experience, delivery mode and "since" now. Scores and on-time come from POs and GRNs later. Vendor ID = vendor code, which could be generated automatically. |
| 5 | Payment rights | `pay` is held by **Accounts only**: "only the accountant releases payment" (L541). | Founder: the Super Admin holds every right. | Ask the founder whether the Super Admin may also release payments. |
| 6 | Bank details | Shown in the vendor detail to anyone who can open the page. | Finance and Super Admin only; full number only with a reason, audited. | Keep ours (stricter). |
| 7 | Sign-in | User ID + password, created by the Super Admin; demo account switcher; passwords stored and shown in plain text. | Email or phone + password; OTP sign-up; set-password links; hashed passwords. | Decide whether to add a "user ID" login name (identity, F). Remove the switcher and plain passwords from the front end. |
| 8 | Vendor portal identity | Every vendor login acts as vendor V001 and can switch to any vendor (L1013, L3573); one buyer only. | Each vendor sees only its own data, with several companies. | The front end adds a company selector (planned after the RFQ inbox) and drops "act as vendor". |
| 9 | Screen access | Page lists per role (`PERM`) and action rights per role (`ACT`, L525–555), with per-person page and right grants. | Permissions per action; per-person grants and denies. Defaults are mostly "deny" (permission-gap register). | Use `PERM` / `ACT` as the source for role defaults; this fills most of the permission-gap register. Map each screen to a permission. |
| 10 | Role names | super_admin, proc_manager, proc_officer, eng_head, eng_officer, project_manager, project_engineer, accounts, ceo, store_keeper, store_incharge, dept_user, vendor | super_admin, procurement_manager, procurement_officer, engineering_head, engineering_officer, project_manager, engineer_in_charge, accounts_finance, ceo, store_manager, store_in_charge, department_head, vendor (+ vendor_admin) | Same 13 roles, different spellings. Map them in the front end. |

## Already matching

- The 15 product and 12 service categories are identical (CATS L469, SVC_CATS L282).
- The vendor types Manufacturer / Trader / Stockist / Fabricator are present; ours also has
  Distributor.
- The register-vendor form fields match `POST /vendors/relationships/add-vendor`.
  Name, GSTIN and one category are required in both.
- Vendor Management filters (kind, category, state, status, search) and the four count
  boxes match `GET /vendors/relationships` and `…/summary`.
- Vendor documents (GST certificate, PAN, cancelled cheque) match the document types.
- The company wizard (size suggestion, details fields) matches `/register/size-suggestion`
  and `/register/buyer`.
- The organisation presets and rules (simple / small / mid / large; min quotes, stock
  guard, tolerance, GST hold, non-L1 reason) match `/organisation/...`.

## Suggested order (back end only)

1. **Decide** items 1, 2, 5 and 7 above.
2. **Ayush:** finish what the built platform almost covers — list / create users for
   Users & Access Control, and the org chart (wizard step 3) for Company Registration;
   then `projects` (which also unblocks Savitri's Project Teams), CAPEX and the tender
   plan, then requisitions (needs Aarya's approval engine), RFQ, quotation comparison and
   purchase orders; Dashboard and CEO Summary last, because they read everyone's numbers.
3. **Aarya:** the vendor fields (item 4), the contractor kind (item 1) and the approval
   engine are done. Next: delivery / GRN, invoices, GST verification, payables and ledger, service
   orders, bulk orders, inventory, and the reports that read from them.
4. **Savitri:** Material Master and Service Master (categories must match the 15 product
   and 12 service vendor categories), Notification Center (every screen sends alerts
   here), and Project Teams once Ayush's `projects` module publishes its interface.
5. **Later pool, unassigned:** AI Procurement Planner, Market Rate Intelligence,
   Negotiation & Auction, AI Procurement Assistant.
6. **Only when all of that is built and checked:** connect the front end, screen by screen.
