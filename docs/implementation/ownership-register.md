# Ownership register — Ayush, Aarya, Savitri

Status: current. Source: **Team Task Split, 26 Nov 2026**
(`docs/implementation/team-task-split.pdf`), which supersedes the two-workstream split of
22 Nov (ADR-0015) and the "everything not Ayush's is Aarya's" decision of 25 Nov. Recorded
as ADR-0017.

**What changed on 26 Nov:** three people instead of two; work is divided **by screen**, not
by module. Ayush and Aarya have 13 screens each plus one half of the shared purchase-order
screen; Savitri starts with 4 separate screens; the 4 hardest screens are kept for later and
go to whoever is free.

13 + 13 + 4 + 4 = 34 screens, plus the purchase-order screen Ayush and Aarya share = **35**.

## 1. Screen split (authoritative)

| # | Ayush | Aarya | Savitri | Later pool (whoever is free) |
|---|---|---|---|---|
| 1 | Sign in | Vendor Management | Material Master | AI Procurement Planner |
| 2 | Users & Access Control | Vendor Portal | Service Master | ~~Market Rate Intelligence~~ (moved to Aarya, 8 Dec 2026) |
| 3 | Company Registration & Org Chart | Approval Workflow | Project Teams | Negotiation & Auction |
| 4 | Organisation Setup & Rules | Approval Workflow Setup | Notification Center | AI Procurement Assistant |
| 5 | Department Views | Receive Material | | |
| 6 | Tender & Project Plan | Bills & Payables | | |
| 7 | Projects & Budget | Party Ledger & Payments | | |
| 8 | Material Requisitions | GST Verification | | |
| 9 | RFQ Management | Service Orders | | |
| 10 | AI Quotation Comparison | Bulk Orders & Call-offs | | |
| 11 | Project & CAPEX Setup | Inventory & Assets | | |
| 12 | Dashboard | Analytics & Reports | | |
| 13 | CEO Summary | Past Data & Forecast | | |
| + | Purchase orders (Ayush's half of "POs, Delivery & Invoices") | Delivery, goods receipt and invoices (Aarya's half of the same screen) | | |
| + | | Market Rate Intelligence (from the later pool, 8 Dec 2026: founder asked for official price movement and forecast) | | |

**In words.** Ayush: sign-in, users and company setup, projects and the sourcing flow
(requisitions, RFQs, quotation comparison), Dashboard and CEO Summary. Aarya: vendors and
the vendor portal, the approval engine, receiving, bills, payments, GST, orders, inventory
and reports. Savitri: four separate screens to start with; when they are done, more screens
are given or the later pool is shared out.

### Why the 4 are kept for later
These are the hardest and most time-consuming screens. They sit on top of the main buying
flow, so the system works without them. Two came from Aarya's list and two from Ayush's, so
both still have exactly 13.

| Screen | Why it takes longer |
|---|---|
| AI Procurement Planner | AI that plans purchases from tenders and project plans. |
| Market Rate Intelligence | **Taken by Aarya, 8 Dec 2026.** Source chosen: free and official only — the Office of the Economic Adviser's monthly WPI item index. Built 8 Dec. |
| Negotiation & Auction | Live online bidding between vendors, with strict fairness rules. |
| AI Procurement Assistant | **Taken by Ayush, 29 Dec 2026**; the part that needs no AI provider is built. An AI chat over all company data that must never show a person what they are not allowed to see. |

## 2. Module ownership (derived from the screen split)

One owner per module. The owner writes its code, migrations, tests and docs. Nobody edits
another owner's **business** module: cross-module needs go through that module's published
`public` interface, versioned events, or a change request to its owner. The automated
module-boundary checks (`backend/tests/test_boundaries.py`) stay in force for everyone and
decide which *code* may touch which tables, independently of who owns the code.

### Platform (always installed) — shared base

The shared base (login, permissions, history log, file storage) may be changed by anyone, in
small separate commits, telling the others. Ayush coordinates module boundaries and
integration contracts; contract changes are agreed by the owners involved.

| Module | Owner | Status |
|---|---|---|
| core (tenancy, sessions, registry, outbox, SQL helpers) | shared | built (PR #2) |
| organisations | shared | built (PRs #2, #4) |
| audit | shared | built (PR #2) |
| entitlements | shared | built (PR #2) |
| jobs | shared | built (PR #2) |
| identity | shared | built (PR #3) |
| onboarding | shared | built (PR #4) |
| access (roles, permissions, scopes, Super Admin policy, recovery) | shared | built (PR #5) |
| documents | shared, consumed by all | built by Aarya, 25 Nov 2026 |
| relay (event delivery) | shared, consumed by all | **built 30 Nov 2026** by Ayush — `module-specifications/relay.md` |
| org chart / team management | **Ayush** (26 Nov: "Company Registration & Org Chart") | **built 4 Dec 2026** — `org_chart_entries` in `organisations` |
| workflow (approval engine) | **Aarya** (Approval Workflow + its Setup screen) | built 30 Nov 2026 (PR #26, `module-specifications/workflow.md`) |
| projects (projects, departments, members) | **Ayush** | **built 30 Nov 2026** — `module-specifications/projects.md` |
| relay (event delivery) | shared, consumed by all | **built 30 Nov 2026** — `module-specifications/relay.md` |
| notifications | **Savitri** (Notification Center) | **Core backend completed (1 Dec 2026).** All five PRs merged into `main` (#30, #31, #32, #34, #35): inbox, reminder rules, upcoming events framework, manual in-app delivery, Sent Log, dashboard, security, and IST business-day fix. Cross-module event sources, external messaging providers and automatic scheduling remain for later (`module-specifications/notifications.md`). |
| ai_gateway | **Ayush**, consumed by all | not built |

### Optional (licensable) business modules

| Module | Owner | Screens it serves |
|---|---|---|
| capex (project setup wizard, BOQ, CAPEX plan, allocations, calendar, tender extraction) | **Ayush** | Project & CAPEX Setup, Tender & Project Plan, Projects & Budget — **built 4 Dec 2026** (wizard, BOQ, plan, allocations; calendar and tender extraction open) |
| requisitions (material, service, small store items) | **Ayush** | Material Requisitions — **built 4 Dec 2026**: all three kinds, bulk upload, attachments. Only the stock guard is left, and it waits on Inventory & Assets. |
| rfq | **Ayush** | RFQ Management — **built 4 Dec 2026** (queue, create, release rule, close; quotes and AI ranking open) |
| quotations (quote intake, comparison) | **Ayush** | AI Quotation Comparison |
| purchase_orders | **Ayush** | POs (his half of the shared screen) |
| analytics — dashboards and CEO roll-up | **Ayush** | Dashboard, CEO Summary |
| materials (Material Master) | **Savitri** (moved from Ayush, 26 Nov) | Material Master — backend complete 1 Dec 2026 (catalogue, endpoints, bulk upload, quantity ledger, price history, published events); event consumption waits on other modules |
| services (Service Master) | **Savitri** (moved from Ayush, 26 Nov) | Service Master — Phase 2 built 4 Dec 2026 (bulk import and awarded-quantity ledger); Phase 1 built 2 Dec 2026 (catalogue tables and management endpoints) |
| vendors (global profile, Layer A verification, Layer B relationships) | **Aarya** | Vendor Management |
| vendor_portal | **Aarya** | Vendor Portal — RFQ inbox, notices and dashboard boxes **built 4 Dec 2026** (quote form waits for quotations) |
| receiving (delivery / grn) | **Aarya** | Receive Material, delivery half of the shared screen — **built 8–9 Dec 2026** (`rcv_0001`, `rcv_0002`): expected deliveries, challans, material GRN, stock, service GRN, site purchases (bill to Bills & Payables), in-charge confirmation. |
| invoices / gst | **Aarya** | GST Verification, invoices half of the shared screen — invoices and the three-way match **built 9 Dec 2026** (`invoices`, `pinv_0001`) |
| payables (bills, party ledger, payments, TDS, retention), bank_reconciliation | **Aarya** | Bills & Payables, Party Ledger & Payments |
| service_orders | **Aarya** | Service Orders |
| bulk_orders (call-offs) | **Aarya** | Bulk Orders & Call-offs |
| inventory / assets (stores and sites, stock, fixed assets, reusable material) | **Aarya** | Inventory & Assets — part 1 **built 5 Dec 2026** (`inv_0001`): stores and sites, stock and movements, assets with depreciation, reusable material, overview, reports, bulk upload. Site purchases and the over-procurement check later. |
| reporting (reports, past data, forecast) | **Aarya** | Analytics & Reports, Past Data & Forecast — Past Data & Forecast **built 5 Dec 2026** (Analytics & Reports later) |
| negotiation | **Aarya** (from the later pool, 25 Dec 2026) | Negotiation & Auction — built 25 Dec 2026 |
| procurement_planner | **later pool** (was Aarya) | AI Procurement Planner |
| market_rates | **Aarya** (from the later pool, 8 Dec 2026) | Market Rate Intelligence — built 8 Dec 2026 |
| procurement_assistant | **Ayush** (from the later pool, 29 Dec 2026) | AI Procurement Assistant — the part that needs no AI provider **built 29 Dec 2026** (`ast_0001`) |

## 3. Work that needs teamwork

| Shared piece | Who | What to agree on |
|---|---|---|
| POs, Delivery & Invoices | Ayush + Aarya | Ayush makes the purchase order; Aarya's delivery, goods receipt and invoices read it. |
| Approval engine | Aarya builds, Ayush uses | Requisitions, purchase orders, CAPEX and bills all go through it. |
| RFQs to vendors | Ayush uses Aarya's vendors | RFQs go only to vendors the company has approved (`vendors.public.eligible_vendors`). |
| Vendor Portal: RFQs and quotes | Aarya + Ayush | The vendor's RFQ inbox and quote form sit on Ayush's RFQ and quotation parts. |
| Project Teams | Savitri + Ayush | Teams belong to projects, which Ayush builds. **Screen read side built 5 Dec 2026** (`project_teams`, read-only on `projects.public`, no table and no migration) — `module-specifications/project-teams.md`. **Sites and stores added 7 Dec 2026**: read only, through `inventory.public.stores_of` and a store directory port wired in the composition root, safe for a company without the Inventory licence. A store's manager and in-charge are not reported, because `stores_of` does not return them. |
| Material & Service Masters | Savitri, used by all | Categories must match the 15 product and 12 service vendor categories. |
| Notification Center | Savitri, used by all | Every screen sends its alerts here (in-app, email, SMS). |
| Material Reconciliation | Savitri | Founder’s task list: after BOQ and Our Rules. **Built 2 Jan 2027** (`reconciliation`) — `module-specifications/reconciliation.md` |
| Dashboards & reports | Ayush + Aarya | They read numbers from everyone's screens. |

## 4. How we work

- The **back end is built first**, for every screen. The front end is connected only after
  the back end is complete and checked.
- Each piece of work goes on **its own branch**. Pull requests are raised and merged into
  `main`.
- The **shared base** (login, permissions, history log, file storage) can be changed by
  anyone, in small steps, telling the others.
- **Nobody changes another person's screens.** Ask the owner, or use what their part offers.

## 5. Shared files (coordinated by Ayush; change by small, separate commits)

| File | Why shared | Rule |
|---|---|---|
| `backend/app/main.py` (`PLATFORM_PACKAGES`, `OPTIONAL_PACKAGES`) | registers modules | each PR adds only its own line |
| `backend/alembic.ini` (`version_locations`) | lists migration folders | each PR adds only its own line |
| `backend/tests/conftest.py`, `backend/tests/architecture.py` | shared harness | changes reviewed by the owners affected |
| `docs/architecture/*`, `docs/implementation/roadmap.md`, registers | shared truth | owner of the change updates; coordinator reviews |

Standing proposal for the coordinator: discover modules and migration folders from
manifests instead of the two hand-edited lists, removing the main merge-conflict hotspot.

## 6. Open questions raised by the 26 Nov split

| # | Question | Why it matters |
|---|---|---|
| O-1 | **Site Purchases** was Aarya's on 25 Nov but does not appear among the 35 screens of 26 Nov. Dropped, renamed, or folded into another screen? | Nobody is building it today. |
| O-2 | ~~Project Teams is Savitri's screen, but project members live in Ayush's `projects` module.~~ **Answered 30 Nov 2026:** `projects` publishes `team`, `assign`, `remove` and `set_departments`; Savitri builds the screen on `projects.public` and writes no migration. | Settled. |
| O-3 | `materials` and `services` moved to Savitri, but `capex` hard-depends on both (ADR-0015). Does Savitri build them to the `capex` contract, or does Ayush publish the contract first? | Blocks Project & CAPEX Setup. |
| O-4 | The later pool has no owner and no date. Who picks a screen up, and on what signal? | Four screens have no plan. |
| O-5 | Savitri's next 4 screens are "given when the first 4 are done". From which list? | Avoids a second re-split. |
| O-7 | ~~Should **service requisitions** make Service Master a hard dependency of `requisitions`?~~ **Answered 4 Dec 2026: no.** The founder's form asks a service requisition for a work description, an SAC and a scope, never for a catalogue pick, so the two modules stay separable and nobody is forced to license both. Revisit only if the team wants catalogue services. | Settled. |
| O-8 | **Still unanswered after the 11 Dec round** (it was not reached). **Who is told that a quotation has arrived, and may the vendor be named before the deadline?** `quotations.quote_submitted` is published from 7 Dec, so the notice is now buildable — but no source says who should get it, and BR-304 seals the quote until the deadline. The event's payload deliberately carries no commercial terms; whether naming the vendor before the deadline is acceptable is a founder's call, not a coding one. Until it is answered nothing consumes the event. | A "a vendor has quoted" notice cannot be written without it. |
| O-9 | ~~**Who inside a company may spend its AI budget, and who may see what it cost?**~~ **Answered 11 Dec 2026 (founder): the Super Admin, for both** (see `docs/founder-requirements/founder-answers-11dec2026.md`). The gateway still has no per-company meter or limit to enforce it with, and with one installation-wide `GOXL_AI_PROVIDER` key one key serves every company - so the spending rule has nowhere to live until that is built. Original question: `ai_gateway` is a platform module, so it declares no capability or permission of its own: it checks only that the company has licensed the *asking* module, and the asking module's own route decides who may press the button. That is deliberate — a gateway that held its own permission would have to be granted alongside every module that uses it — but it means a per-capability cost limit, or a rule like "only a Procurement Manager may run a tender extraction", has nowhere to live today. The usage and cost endpoint is likewise open to everybody in the company. Both need answering before a paid provider is switched on (**D24**), not before. | Without it, an approved provider could be spent by anyone holding any AI-using module's permission. |
| O-10 | ~~**Who may sign off a tender condition?**~~ **Answered 11 Dec 2026 (founder): the Super Admin alone**, which **replaces** the 8 Dec instruction (see `docs/founder-requirements/founder-answers-11dec2026.md`). `acc_0014` granted `capex.tender.view` and `capex.tender.review` to eight designations; a new access migration must take the review permission back. Original question: From 8 Dec the Tender & Project Plan screen records a decision per clause (accept, correct, reject) with a risk rating and a note. `role-screen-access.md` gives the *screen* to eight roles, but its action table has **no row** for reviewing a clause, and the journey PDF puts "reviews tender clauses" in the AI column - so no source says who may settle one. On the founder's instruction (8 Dec) `capex.tender.review` was given to the same eight roles the screen is given to, which is what the prototype does: there the comment box and "mark reviewed" are gated by page access alone. If a clause review is meant to be narrower - the Project Manager and the Engineering Head, say - a Super Admin can take the permission away per role or per person today, but the default should be corrected. | A penalty clause accepted by the wrong person is a commercial exposure, and the default is what most companies will keep. |
| O-12 | **Who keeps a project's procurement plan?** The planner was built on 29 Dec and its screen row gives nine designations the right to *see* it, but the action table has no row for adding a material, moving a date or changing a lead time. It is given to the five designations that raise requisitions and can open the screen - the plan is the thing that becomes a requisition - which is a reading, not an instruction. A Super Admin can take it away per role or per person today. | A date moved by the wrong person changes when the company buys, and the default is what most companies will keep. |
| O-11 | ~~**Should `workflow` publish an approvals summary and a "waiting for me" count?**~~ **Settled and built.** Answered 11 Dec 2026 (founder): yes - every person's home page shows the approvals waiting on them. `workflow` published `approvals_summary` and `waiting_for`, and the Dashboard and the CEO Summary have read them since 25 Dec 2026, on all four views. What is still not published is **who holds** each approval, so the box counts and values, it does not name people. (see `docs/founder-requirements/founder-answers-11dec2026.md`). The ask on `workflow` (Aarya) stands as written below. Original question: From 9 Dec the Dashboard and the CEO Summary both want one box: how many approvals are waiting, what they are worth, and how many are waiting for *me*. `workflow` is Aarya's and publishes `start`, `for_subject` and the holds - it has an inbox in its service but nothing public, so `analytics` names `pending_approvals` as absent rather than reading another module's tables (architecture rule 3) or editing somebody else's module (section 4). The ask is two functions on `workflow.public`: a company-wide summary (count and value by state, scoped as the inbox is) and a count for one person. | A box on two screens of every company's home page, and the only unbuilt figure there that needs no new records - the data exists today. **Answered 9 Dec 2026 (Aarya): yes — `workflow.public.approvals_summary(db, actor)` and `workflow.public.waiting_for(db, actor)`, see workflow.md. Wiring it into `analytics` (the `pending_approvals` reader in `wire_analytics`) is Ayush's.** |
| O-6 | ~~Who owns **sites** and **stores**?~~ **Answered 5 Dec 2026: Aarya**, in `inventory` (`inventory_stores`). The Super Admin adds them; naming a Store Manager / In-charge grants the `store` scope. Project Teams reads them through `inventory.public.stores_of(project_id)`. | Settled. |
