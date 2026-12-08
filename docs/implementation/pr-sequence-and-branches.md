# PR sequence and branch strategy

Status: updated 5 Dec 2026 for the three-person screen split (ADR-0017,
`docs/implementation/team-task-split.pdf`). Owners are in `ownership-register.md`.

## Current state (checked 5 Dec 2026)

- **`main` is current**, at `7084931` (PR #53, which carried Y10 and Y11). Branch from
  `main`.
- **Platform built** (14): core, organisations, audit, entitlements, jobs, identity,
  onboarding, access, documents, projects, project_teams, history, notifications,
  **relay** and Aarya's **approval engine** (`workflow`: three ladders, amount bands,
  inbox, presets, holds, events).
- **Modules built** (13): `capex`, `inventory`, `materials`, `payables`,
  **`purchase_orders`**, **`quotations`**, `reporting`, `requisitions`, `rfq`,
  `service_orders`, `services`, `vendor_portal`, `vendors`.
- **Health on `main`:** 979 tests pass against a freshly built database; ruff and
  `mypy --strict` clean over 170 source files; CI `check` green.
- **The event relay works end to end.** Consumers register with
  `@on(event_type, version=..., consumer=..., capability=...)`, and the
  approve → relay → settle chain is exercised by `requisitions`, `quotations` and
  `purchase_orders`. A scheduled worker to call `drain()` in production is still a
  deployment decision.
- **A vendor's action now reaches the buying company's event stream** (7 Dec, ADR-0018).
  It could not before: a vendor tenant session cannot publish an outbox event or notify
  into the *buyer's* organisation under forced RLS, so `quotations.quote_submitted` went
  unpublished and BR-402's "tell the buyer the vendor acknowledged" half was unsendable.
  Core migration 0003 adds one `SECURITY DEFINER` function, `outbox_publish_on_behalf`,
  whose guard is a **missing grant**: the application role serves every request — a
  vendor's included — and may not call it, so only another `SECURITY DEFINER` function
  written in a migration can. Neither RLS rule is widened, and the notice itself is still
  written on the buyer's side by a relay handler.

## Order (by screen owner, after the 26 Nov split)

Three people now work in parallel. The only hard ordering left is between modules that
depend on each other.

### Ayush

| Step | Branch label | Contents | Blocked by |
|---|---|---|---|
| ~~Y1~~ | ~~`users-and-access`~~ | ~~List users; invite a user.~~ **Done 30 Nov 2026**: `GET/POST /access/users`, resend link, roles and scopes at creation. | — |
| ~~Y2~~ | ~~`org-chart`~~ | ~~Org chart (wizard step 3).~~ **Done 4 Dec 2026.** | — |
| ~~Y3~~ | ~~`org-setup-gaps`~~ | ~~Stock guard "off", the CAPEX rule, modules on/off, renaming designations.~~ **Done 4 Dec 2026.** | — |
| ~~Y4~~ | ~~`projects`~~ | ~~`projects` platform module.~~ **Done 30 Nov 2026**: projects, departments, teams, scoped visibility, events. Savitri's **Project Teams** is unblocked (she builds on `projects.public`). | — |
| Y5 | `ai-gateway` | `ai_gateway` platform module (simulated provider labelled, refused in production) and the deterministic parsing library. **Now the only blocker left for three half-finished screens**: the AI quotation recommendation, AI vendor ranking in RFQ, and reading the tender in Project & CAPEX Setup. | nothing |
| ~~Y0~~ | ~~`relay`~~ | ~~Outbox relay and idempotent consumer framework.~~ **Done 30 Nov 2026.** | — |
| ~~Y6~~ | ~~`capex`~~ | ~~CAPEX drafts, BOQ import, **Project & CAPEX Setup**.~~ **Done 4 Dec 2026**: all four steps and one atomic create. Tender reading waits on `ai_gateway`; the calendar and the Material Master write-back are open. | — |
| Y7 | `tender-plan` | Tender documents and extraction review. **Tender & Project Plan**. | Y4, Y5, `documents` (built) |
| ~~Y8~~ | ~~`requisitions`~~ | ~~**Material Requisitions**.~~ **Done 4 Dec 2026**: material and small-store requisitions, the approved-quantity check, approval through the engine and the decision back through the relay. Service requisitions open (O-7); the stock guard waits on Inventory & Assets. | — |
| ~~Y9~~ | ~~`rfq`~~ | ~~**RFQ Management**.~~ **Done 4 Dec 2026**: queue, counts, create from an approved requisition, two-vendor rule, eligibility re-checked at release, the Manager/Officer release rule, chase and close. Quotes are Y10. | — |
| ~~Y10~~ | ~~`quotations`~~ | ~~Quote intake and **AI Quotation Comparison**.~~ **Done 5 Dec 2026**: the vendor's quote through the portal, BR-304 sealing until the deadline, the landed-rate comparison and BR-305 ranking, BR-306 flags, the award with a non-L1 reason and the `order` ladder through the relay. The **AI recommendation is absent, not invented** — it waits on Y5; the comparison serves `recommendation: null`. `quotations.quote_submitted` is published from 7 Dec (ADR-0018), with no commercial terms in the payload; who should be told a quote arrived is **O-8**. | — |
| ~~Y11~~ | ~~`purchase-orders`~~ | ~~Purchase orders — Ayush's half of the shared screen.~~ **Done 5 Dec 2026**: one PO per approved award, issued by the relay when the `order` ladder approves (idempotent on the award), BR-401 numbering `PO-<year>-<0001>`, copied terms and the delivery due date, the print view, cancel with a reason, and the vendor's list / acknowledge / dispatch through the portal. `received_quantity` and `call_off_id` are served as `null` and named in `not_available` — they are Aarya's half. Three rules are open (see the module spec): whether a revised PO returns to the `order` ladder and from what value, who closes a PO and on what, and whether to hold a PO when a vendor is suspended between award and approval. **BR-402's notice to the buyer was added 7 Dec** (ADR-0018). | — |
| Y12 | `analytics` | **Dashboard** and **CEO Summary**. | most of the above — they read everyone's numbers |

**Ayush's remaining work is Y5, Y7 and Y12.** Y5 has no blockers and should come first:
it is what Y7 waits on, and three other screens are held half-finished by it. Y12 comes
last, because it reads everyone's numbers — and two of its sources (delivery / GRN and
invoices) are still Aarya's to build.

### Aarya
Vendor fields, the contractor kind, the **approval engine**, `payables`, `service_orders`,
`inventory` and `reporting` are done. Next: Receive Material, the delivery / GRN /
invoices half of the shared purchase-order screen — **now unblocked, because
`purchase_orders.public` is on `main`** — purchase invoices and GST verification part 2,
bulk orders and call-offs, and analytics and reports.

### Savitri
Material Master, Service Master (categories must match the 15 product and 12 service vendor
categories), Notification Center, and Project Teams once Ayush's `projects` module is in.

### Later pool (no owner yet)
AI Procurement Planner, Negotiation & Auction, AI Procurement Assistant. (Market Rate
Intelligence moved to Aarya on 8 Dec 2026.)

## Branches
- **Naming:** `claude/<name>-<label>-<slug>`, e.g. `claude/ayush-y4-projects`,
  `claude/aarya-approval-engine`, `claude/savitri-material-master`.
- **Base:** start from `main`. If the work depends on something not yet merged, start from
  that branch and target its PR; GitHub retargets to `main` when the base merges.
- **Updating:** merge the base into the head. No rebase or force-push on a branch with an
  open PR, or on one someone else uses.
- **Never** commit to another person's branch, and never change another person's screens.
  Cross-screen needs go through the owning module's `public` interface or a request to its
  owner.
- **Shared files** (`backend/app/main.py`, `backend/alembic.ini`, the test harness,
  architecture docs): one-line, owner-scoped changes; conflicts resolved by Ayush as
  coordinator.
- **Merge into `main`**, not into a session branch — see the current-state note above.

## Every PR
Area report (scope, modules, database, security, acceptance tests) in the description;
ruff, mypy --strict, the full suite, and the boundary and tenant-isolation tests run and
reported; CI result reported from GitHub; registers updated when a decision or gap is
touched.
