# Prototype ↔ back end: fit check

Status: 5 Dec 2026 (screen table and the count below re-checked after Y10 `quotations`
and Y11 `purchase_orders` merged; the sections on connecting the two and on the
disagreements are unchanged from 25 Nov). Compares the front-end prototype
(`frontend/prototype/meridian-procurement-suite.html`) with the back end as built on
`main` at `7084931`.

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
| 2 | Dashboard (Overview) | Ayush | Partly | Built 9 Dec (`analytics`, Y12): the prototype's **four views** (management, procurement, engineering, finance), the designation that lands on each taken from its own `viewOf` map, and any of the four servable by name. Real figures: approved CAPEX, tender value and planned saving per project (`capex`), **committed** value and its share of CAPEX with a monthly series (new `purchase_orders.committed`), RFQ counts against the company's own minimum quotations, purchase-order counts with overdue and due-within-10-days, requisitions by project and department, and tender conditions by the risk a person rated. Every figure is read live from the owning module's `public`; this module owns no table. What the prototype draws and this cannot is **named on the screen** with a reason, not zeroed: actual spend, savings achieved, cycle time against a target, vendor performance, approvals waiting (**O-11**), items overdue to procure (**BRG-C1 / BRG-C3**), stock totals, the L1/L2/L3 price distribution, previous years' purchases. **Approvals box added 25 Dec** (O-11): all four views now show what is waiting for a decision, what it is worth and how much waits for the person reading it, read from `workflow.approvals_summary` and `waiting_for`; it is no longer named as a figure that cannot be shown. Who *holds* each approval is still not published. |
| 3 | CEO Summary (Overview) | Ayush | Partly | Built 9 Dec (`analytics`, Y12): headline figures, one row per project, the **department scorecard** (CAPEX share, allocation, requisitions raised) and the absences. The prototype's "AI summary (simulated)" card is served as **deterministic sentences** labelled `method: deterministic`, because its bullets are computed from the figures, not written by a model — and a sentence whose figure is missing is not written at all. Still absent for the same reasons as row 2, plus a red/amber/green project health mark, which no rule defines. **Approvals added 25 Dec** (O-11): the headline carries what is open and what it is worth, and one deterministic sentence says so. |
| 4 | Department Views (Overview) | Ayush | **Mostly** | Everything the screen shows that can be known is served: departments, heads and CAPEX shares (`GET /projects/{id}/departments`), the **CAPEX allocation in rupees** (`GET /capex/projects/{id}/plan`), requisition counts per department (`GET /requisitions/summary`) and one department's requisitions (`GET /requisitions?department_id=`). Three things are still not shown: *committed so far* — `purchase_orders` landed 5 Dec, but it publishes no committed value per project or department, so a reader has to be added on either side; *expected deliveries* (goods receipts, not built); and *the project's stores* (built by Aarya — `inventory.public.stores_of`, O-6 settled 5 Dec; not yet read here). All three are left out rather than shown as zero. |
| 5 | Tender & Project Plan (Plan & Request) | Ayush | **Mostly** | Built 8 Dec inside `capex` (Y7). The documents tab is whole: the tender pack is registered per project (`GET/POST /capex/projects/{id}/tender/documents`) and a person marks each file read. The conditions tab is whole: `GET /capex/projects/{id}/tender/conditions`, type one in, rate the risk, write a note, correct the wording, accept / correct / reject — and `POST .../tender/extract` asks `ai_gateway`, recording whatever comes back as pending suggestions. With no provider approved (D24) a reading produces nothing and the screen says to type the conditions in. **The third tab — the procurement bar chart — is not built and is named in `not_available`**: no lead time or release-by date is stored anywhere (BRG-C1, BRG-C3 unanswered) and the schedule is screen 6. The prototype's per-clause "why it matters" and "suggested action" are also absent: no capability returns either, and the prototype computes them from the contract value. |
| 6 | AI Procurement Planner (Plan & Request) | Later | Not built | |
| 7 | Projects & Budget (Plan & Request) | Ayush | **Mostly** | The project, its contract value, status and departments (`GET /projects`), **tender value, CAPEX budget and planned saving for every project** (`GET /capex/plans`), and requisition counts and values per project (`GET /requisitions/summary`). *Committed* needs a per-project total from `purchase_orders` (the module exists since 5 Dec; this figure is not one of the things it publishes yet), and *actual* needs invoices, which do not exist. The screen has no screenshot or written spec in the sources (evidence **N** in the inventory), so what else it shows is not known. |
| 8 | Material Master (Plan & Request) | Savitri | Not built | The 15 categories already match the vendor categories. |
| 9 | Service Master (Plan & Request) | Savitri | Not built | The 12 service categories match. |
| 10 | Material Requisitions (Plan & Request) | Ayush | **Ready** | Built 4 Dec: all three kinds (material, **service / work**, small store), the approved-quantity check, submit for approval, withdraw, the decision arriving back through the relay, **bulk CSV / Excel upload** (all or nothing, creates drafts) and **drawings and specifications**. Reminders come from `workflow`, which owns the approval. The only thing left is the **stock guard**, which needs Inventory & Assets — nobody has built it, and nothing here pretends to check stock. | **Stock guard built 25 Dec** (BR-202, BR-203): a material requisition is now checked against Inventory & Assets, which arrived on 5 Dec. A company whose guard is `warn` is told what the project holds and asked for a reason; one set to `block` is refused without one; a company without Inventory & Assets, or with the guard off, is told the check did not run rather than shown an empty store. What was on hand at that moment and the reason given are both stored. The prediction half of BR-202 ("this will arrive too late") still needs lead times — BRG-C1, BRG-C3.
| 11 | **Vendor Management** (Source) | Aarya | **Ready** | Table, filters, four count boxes, register vendor, documents, bank and status actions all exist. See the differences below. |
| 12 | RFQ Management (Source) | Ayush | **Mostly** | Built 4 Dec: the requisition queue, the counts, creating an RFQ from an approved requisition with at least two **approved** vendors (re-checked at release), the founder's release rule (Manager releases, Officer hands over), deadlines, suggested vendors with a reason, chase and close. The **quotes** (5 Dec, `quotations.public.quote_counts` feeds the queue's live count) and the **Final approval tab** (the award's `order` ladder, and the PO it raises) are now built. Missing: **AI vendor ranking** (`ai_gateway` is built since 8 Dec and `rfq.match_vendors.v1` is registered, but no provider is approved — **D24** — and no performance data is stored to rank on anyway) and delivering the invitation by e-mail (the portal inbox and notice are built: `vendor_portal`). |
| 13 | AI Quotation Comparison (Source) | Ayush | **Mostly** | Built 5 Dec (`quotations`): the vendor's one quote per RFQ through the portal, **BR-304** — nothing is visible to the buyer until the deadline passes — the comparative statement with the landed rate per unit (basic, freight, GST, discount, in whole paise), **BR-305** ranking L1, L2, L3 on the landed rate with ties broken as the rule says, **BR-306** flags (above the tolerance, incomplete, late), the award with a reason when it is not L1, and the `order` ladder through the relay. Two things are **absent rather than invented**: the **AI recommendation** (`recommendation: null`: `ai_gateway` is built since 8 Dec, but no provider is approved — **D24** — so there is nothing to recommend with) and **market reference rates** (a port is wired; no data source is chosen — D25). |
| 14 | Market Rate Intelligence (Source) | Aarya | **Mostly** | Built 8 Dec (`market_rates`): official WPI price index per material (the prototype's cards: latest, month-on-month, 12-month change), a material's 12 months or a January-December year, a 12-month forecast. GoXL loads the official file once for every company. "Vendor quotes vs benchmark" and "Source comparison" (10 Dec) use the benchmark typed into Material Master, the last purchase and the open L1 quote. Missing: a rupee benchmark worked out from the index, and a material's index movement in those panels (to be agreed), and automatic monthly download (needs a scheduler). |
| 15 | Negotiation & Auction (Source) | Later | Not built | |
| 16 | Approval Workflow (Approve & Buy) | Aarya | **Mostly** | The engine is built (30 Nov): inbox, summary, list, detail with steps and history, approve / reject / clarify, resubmit, withdraw, holds. It has nothing to approve yet until requisitions, POs and bills exist. |
| 17 | Bulk Orders & Call-offs (Approve & Buy) | Aarya | **Mostly** | Built 10 Dec in `bulk_orders` (`/bulk-orders`): the four boxes, Active / All / Call-off POs / **Billing by site** tabs, "Direct bulk order" with site allocations (approved vendor only, Material Master item, CAPEX discount and saving), approval above the bulk limit (₹25 lakh on the Simple rule) on the order ladder, assign / change site quantities (BR-007, BR-407), call-offs within the site balance, minimum and notice days, close remaining balance, the **bulk order utilisation report** in Analytics & Reports, and BR-007 in Inventory (a site holding bulk quantity cannot be switched off). Each call-off publishes `bulk_orders.call_off_released`. Waiting on Ayush: the call-off PO itself and the bulk RFQ path (`purchase_orders`, `rfq`); until then invoiced and paid stay 0. See `bulk-orders.md`. |
| 18 | Bills & Payables (Approve & Buy) | Aarya | **Ready** | Built 4 Dec (`payables`): legacy bills and import, bills from service orders, request payment through the payment ladder, ageing, reminders. Bills from purchase invoices built 9 Dec (`invoices`: every unpaid invoice is a pending bill). 9 Dec: "Delivered, not yet invoiced" (accrued liability) and undelivered commitments in `/payables/bills/summary`. |
| 19 | Service Orders (Approve & Buy) | Aarya | **Ready** | Built 3–4 Dec (`service_orders`): orders from Service Master lines, RA bills on certified quantity, certify / approve, invoice, payment, retention and closing. |
| 20 | Party Ledger & Payments (Approve & Buy) | Aarya | **Ready** | Built 1–2 Dec (`payables`): vendor ledger, opening balances, payments with UTR, bank statement matching, vendor statement. 9 Dec: TDS and retention — the party-wise summary's Billed, Paid, TDS, Advance, Retention held columns and its export (`/payables/parties.csv`); payments against purchase invoices through `invoices`. TDS sections for goods (194Q) are a client question (L1). |
| 21 | GST Verification (Approve & Buy) | Aarya | **Mostly** | Part 1 built 4 Dec: GSTR-2B upload, matching, holds and manual reconcile. Part 2 built 10 Dec: Vendor GST compliance tab (`/payables/gst/vendors`), "Ask vendor to file / pay GST" (the Notification Center's send, `reminder_key`), the vendor's GST tab with ARN upload (`/payables/me/gst/...`), and verify / reject proof (clears the month's missing invoices and their hold). Only the GST portal sync and GSTR-3B without a proof need a GSP. This is GSTR-1, 3B and 2B reconciliation for invoices, different from our sign-up GSTIN / PAN check. |
| 22 | Inventory & Assets (Approve & Buy) | Aarya | **Ready** | Built 5 Dec (`inventory`): stores and sites, stock with issue / return / transfer / count and its ledger, fixed assets with the project's depreciation policy, reusable material, Overview, Reports and bulk upload (stock, assets, reusable). Receipts from goods receipts and site purchases arrive through Receive Material (8-9 Dec). The **over-procurement check** (open requisitions against stock, the Overview's *Possible over-procurement* box and the *guard* report) was added 10 Dec: open requisitions reach Inventory through a source Receive Material registers. |
| 23 | POs, Delivery & Invoices (Approve & Buy) | Ayush (POs) + Aarya | **Mostly** | **Ayush's half built 5 Dec** (`purchase_orders`): one PO per approved award, written by the relay when the `order` ladder approves and idempotent on the award, **BR-401** numbering `PO-<year>-<0001>`, terms copied from the quote that was approved and the delivery due date computed from them, the All / Open / Closed tabs and count boxes, the PO document view, and cancel with a reason. The vendor's side is live in the portal: its own orders, **BR-402** acknowledgement, and dispatch date with the LR or docket number. **Aarya's half is built**: delivery and GRN (`receiving`, 8–9 Dec) and **invoices with the three-way match** (`invoices`, 9 Dec: vendor or Accounts submits per PO line, PO vs GRN vs invoice within the company's tolerance, mismatch hold and override with a comment, duplicate block, payment ladder, Pay & UTR). The PO listing's *received* column and call-off link are still served as `null` by `purchase_orders`; it can now read `receiving.public.received_by_order` and `invoices.public.summary` for its "Invoices to action" box. Three rules are open: whether a revised PO returns to the `order` ladder and from what value, who closes a PO and on what, and whether to hold a PO when a vendor is suspended between award and approval. **BR-402's notice to the buyer was added 7 Dec** (ADR-0018): the acknowledgement publishes into the buying company's stream through the one guarded cross-tenant entry point, and a relay handler tells whoever awarded the order. **The received column was wired on 25 Dec**: each order line carries what Receive Material accepted, and the order a status of none / part / full. There is no single received quantity for a whole order, because an order can carry two units of measure. A company without Receive Material still sees the column named as not available rather than a zero. |
| 24 | Receive Material (Approve & Buy) | Aarya | **Ready** | **Built 8–9 Dec** (`receiving`), all five tabs: *Material deliveries*, *Challans & material GRNs* (challan with **BR-403**, GRN with accepted = received − rejected and stock once, **BR-405**), *Service GRN* (work accepted at site against an acknowledged service order, per line, up to the balance), *Site purchases (≤ ₹50,000)* (challan and bill together from an approved vendor, **BR-406**; the bill goes to Bills & Payables for Accounts), and *For in-charge confirmation* across all three. Store people see only their own stores (**BR-404**). `receiving.grn_recorded` and `receiving.service_grn_recorded` are published. Confirmation is not yet routed by department. |
| 25 | Analytics & Reports (Insights) | Aarya | **Mostly** | Built 10 Dec in `reporting`: **Management analytics** (`GET /reporting/analytics`: total procurement value, savings vs tender, average requisition-to-PO days, the requisition funnel, committed by category, savings by project), the **eleven reports** with preview and CSV export (`GET /reporting/reports`, `/reports/{id}`, `/reports/{id}/export.csv`), and the **Audit log** tab (the history log, `/history/*`). Not available, with the reason shown: vendor performance report and score chart and on-time % (nothing records vendor scores), AI score / recommendation (no AI provider), cycle-time target (not this company's figure yet). Excel and PDF export: CSV only, as the prototype. |
| 26 | Past Data & Forecast (Insights) | Aarya | **Ready** | Built 5 Dec (`reporting`): import (file or pasted, preview, skipped rows, guessed category, remove with reason), the Analysis tab figures and charts, the AI forecast (the prototype's own method). Purchase orders made in the suite counted beside the imports since 8 Dec. The forecast's **Live-project BOQ balance** and **Plan check** columns added 10 Dec (approved minus ordered on active projects, from Material Master and purchase orders). The screen's "Ask the AI assistant" button opens the AI Procurement Assistant (later pool), which is a separate screen. |
| 27 | Notification Center (Insights) | Savitri | Not built | The email / SMS port exists (simulated). |
| 28 | AI Procurement Assistant (Insights) | Later | Not built | Uses Ayush's `ai_gateway` (built 8 Dec), but has no capability registered for it yet, and a conversational capability is a different shape from the five extraction ones. Must never show a person what they are not allowed to see. |
| 29 | Company Registration & Org Chart (Super Admin) | Ayush | **Ready** | Steps 1–2 (`/register/buyer`, size suggestion) and, since 4 Dec, **step 3 the org chart**: `GET/PUT /organisation/chart`, saved whole, names required, a manager must be in the chart, loops refused by the database, links kept across an edit. The prototype's list of several companies with "Activate" is a demo device; in the real system each company is its own workspace (ADR-0003). |
| 30 | Project & CAPEX Setup (Super Admin) | Ayush | **Mostly** | Built 4 Dec: all four steps — draft, BOQ import and paste, the quantity formulator, the totals, and one atomic create of the project, its departments, the CAPEX plan and every allocation. Missing: reading the tender (`ai_gateway` and the PDF/.docx parsing library are built since 8 Dec; the extraction review flow is Y7 and no provider is approved — **D24**), the setup workbook's Project and Departments sheets (**BRG-P4**), demo projects (**BRG-P5**), writing the BOQ into Material Master, and the procurement calendar. |
| 31 | Project Teams (Super Admin) | Savitri + Ayush | **Partly** | The team half is ready (30 Nov): `projects.public` publishes `team`, `assign`, `remove`, `set_departments`, and assigning a person grants the project scope the approvals read. **Sites and stores are built in Aarya's `inventory` (5 Dec, O-6 settled)**; the screen reads them through `inventory.public.stores_of(project_id)`. |
| 32 | Approval Workflow Setup (Super Admin) | Aarya | **Mostly** | Built 30 Nov: per-ladder amount bands and role chains, versioned rules with history, per-project override, and the four presets. 9 Dec: the requisition tab's "Require approval before procurement acts" switch (`/approvals/settings`) and the manufacturer's Simple chain. The tolerance box is served by `/organisation`. |
| 33 | Organisation Setup & Rules (Super Admin) | Ayush | **Ready** | Presets, minimum quotes, match tolerance, GST hold and the non-L1 reason already existed. Added 4 Dec: stock guard **"off"**, the **CAPEX-justification rule**, the company **switching its own modules on and off** (`/organisation/modules`, refused while something still depends on one) and **renaming designations** (`/access/designations`, label only — rights never move). Open: which modules each preset hides is a documented gap in the sources, so applying a preset does not switch modules. |
| 34 | Users & Access Control (Super Admin) | Ayush | **Ready** | Built 30 Nov: the accounts list with roles and scopes, create a colleague with roles and scopes at once, and resend the set-password link. No password is chosen by the administrator and none is ever returned — the person sets their own through a single-use link, as the production note requires. Roles, per-person grants and denies, scopes and enable / disable already existed. **Which designations see what is still deny-by-default** (permission-gap register), which is a company-wide decision, not this screen's. |
| 35 | **Vendor Portal** (Vendor side) | Aarya | **Mostly** | Dashboard, profile, documents, bank, team, invitations and applications are ready. RFQ inbox, its notices and dashboard boxes built 4 Dec (`/portal`). Built 5 Dec: the **quote form** and the vendor's list of its own quotes (`quotations`), and the vendor's **purchase orders** with acknowledge and dispatch (`purchase_orders`). The portal's own screens now read them: "My quotation" on each RFQ, the **quotations submitted** count, new invitations counted only when not yet quoted, the vendor's quotations list and the **quotation document** (`/portal/quotations`, 5 Dec). Built 7 Dec: the portal's **purchase orders tab** (`/portal/purchase-orders`, with when acknowledge and "mark dispatched" apply), the dashboard's **Awarded POs** and **Deliveries scheduled**, "Acknowledge PO" in Action required, and a notice to the vendor's team when a PO is issued. Built 9 Dec: the vendor's **purchase invoices** (`/invoices/me`: submit against its own PO, see status and any return reason). Built 10 Dec: the vendor's **GST tab** (`/payables/me/gst/{company}`: return months, invoices not reconciled, ARN / challan upload); the statement is `/payables/me/statements`. Built 10 Dec: the **Received** column, invoiced and still-to-invoice quantities on each order, the dashboard's **Invoices submitted / paid** and **Invoice due** tasks. Still waiting: negotiation (later pool), the "Buyer rating" box (founder rule for vendor scores), the reminder notice (`rfq.reminded` event from `rfq`). The vendor is **not** told by e-mail that a quote or PO is waiting — the portal shows it, but the notice out of the buyer's organisation is part of the notification work. |

**In numbers (9 Dec):** 35 screens. **6 ready** (Material Requisitions, Vendor
Management, Service Orders, Company Registration & Org Chart, Organisation Setup & Rules,
Users & Access Control), **20 partly or mostly**, **9 not built**. The three that moved
since 5 Dec are Ayush's last three — Tender & Project Plan (Y7, 8 Dec), Dashboard and CEO
Summary (Y12, 9 Dec) — so **nothing on this list is waiting on Ayush**. Of the 9 not
built, 2 are Aarya's (Bulk Orders & Call-offs, Receive Material), 3 are Savitri's
(Material Master, Service Master, Notification Center) and 4 are in the later pool.
Nothing is wholly unstarted on the shared purchase-order screen any more: Ayush's half of
it is built and Aarya's is not.

What is holding the 20 half-built screens, in order of how many it blocks:
- **An approved AI provider — decision D24, not code** — 3 screens: the AI quotation
  recommendation, AI vendor ranking in RFQ, reading the tender in Project & CAPEX Setup.
  `ai_gateway` itself was built on 8 Dec, with all three capabilities registered, so each of
  these is now a short piece of wiring plus its own review-and-accept flow. But until a
  provider is chosen and approved, every one of them would show "enter the values by hand",
  so wiring them first would buy a code path nobody can see working.
- **Aarya's delivery / GRN and invoices** — the received column on the PO screen,
  expected deliveries on Department Views, *actual* on Projects & Budget, purchase
  invoices in Bills & Payables, receipts in Inventory.
- **Readers that are now only a small piece of work**, because the module they need
  landed on 5 Dec: *committed* on Department Views and Projects & Budget, live POs in
  Past Data & Forecast, and the project's stores on Department Views.
- **Decisions, not code** — which modules each preset hides (Organisation Setup), the
  designation defaults in the permission-gap register (Users & Access), the three open PO
  rules, and **O-8**: who is told that a quotation has arrived, now that the event exists.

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
2. **Ayush:** users and access, the org chart, `projects`, CAPEX, requisitions, RFQ,
   quotation comparison and purchase orders are **done** (5 Dec). What is left, in order:
   `ai_gateway` (Y5, 8 Dec), the **tender plan** (Y7, 8 Dec) and the **Dashboard and CEO
   Summary** (Y12, 9 Dec) are done too, which is the whole of Ayush's list. Y12 reads
   everyone's numbers and names the ones nobody publishes yet, so each source Aarya or
   Savitri finishes becomes a panel there with no change to the screens. The three AI
   screens wait on **D24**, not on Ayush.
3. **Aarya:** the vendor fields (item 4), the contractor kind (item 1) and the approval
   engine are done. Next: delivery / GRN, invoices, GST verification, payables and ledger, service
   orders, bulk orders, inventory, and the reports that read from them.
4. **Savitri:** Material Master and Service Master (categories must match the 15 product
   and 12 service vendor categories), Notification Center (every screen sends alerts
   here), and Project Teams once Ayush's `projects` module publishes its interface.
5. **Later pool, unassigned:** AI Procurement Planner, Negotiation & Auction, AI Procurement
   Assistant. (Market Rate Intelligence moved to Aarya on 8 Dec 2026.)
6. **Only when all of that is built and checked:** connect the front end, screen by screen.
