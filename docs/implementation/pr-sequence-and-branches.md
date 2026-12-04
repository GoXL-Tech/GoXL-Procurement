# PR sequence and branch strategy

Status: updated 30 Nov 2026 for the three-person screen split (ADR-0017,
`docs/implementation/team-task-split.pdf`). Owners are in `ownership-register.md`.

## Current state (checked 30 Nov 2026)

- **`main` is current.** PRs #1–#26 are on it. For a few hours PRs #19–#24 sat only on the
  session branch `claude/exciting-wright-nmaspm`; PR #26 carried them across, so branching
  from `main` is correct again.
- **Built:** the platform foundation (core, organisations, audit, entitlements, jobs,
  identity, onboarding, access, documents), Aarya's `vendors` module, the front-end
  prototype as a reference, and — since 30 Nov — Aarya's **approval engine**
  (`app/platform/workflow`: three ladders, amount bands, inbox, presets, holds, events).
- **Not built:** every module of Ayush's. `backend/app/modules/` holds only `vendors`.
- **Unblocked by the approval engine:** requisitions, purchase orders and CAPEX no longer
  wait on it. Modules call `workflow.public.start(...)` and listen to
  `workflow.approval_decided.v1`; they never read its tables.
- **The event relay is built** (30 Nov, `app/platform/relay`). Until then events were
  written to the outbox and never delivered, so "the owning module listens to …" could not
  work and the first module needing to react would have had to read another's tables.
  Consumers now register with `@on(event_type, version=..., consumer=..., capability=...)`.
  No module consumes anything yet; a scheduled worker is still a deployment decision.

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
| Y5 | `ai-gateway` | `ai_gateway` platform module (simulated provider labelled, refused in production) and the deterministic parsing library. | nothing |
| ~~Y0~~ | ~~`relay`~~ | ~~Outbox relay and idempotent consumer framework.~~ **Done 30 Nov 2026.** | — |
| ~~Y6~~ | ~~`capex`~~ | ~~CAPEX drafts, BOQ import, **Project & CAPEX Setup**.~~ **Done 4 Dec 2026**: all four steps and one atomic create. Tender reading waits on `ai_gateway`; the calendar and the Material Master write-back are open. | — |
| Y7 | `tender-plan` | Tender documents and extraction review. **Tender & Project Plan**. | Y4, Y5, `documents` (built) |
| ~~Y8~~ | ~~`requisitions`~~ | ~~**Material Requisitions**.~~ **Done 4 Dec 2026**: material and small-store requisitions, the approved-quantity check, approval through the engine and the decision back through the relay. Service requisitions open (O-7); the stock guard waits on Inventory & Assets. | — |
| ~~Y9~~ | ~~`rfq`~~ | ~~**RFQ Management**.~~ **Done 4 Dec 2026**: queue, counts, create from an approved requisition, two-vendor rule, eligibility re-checked at release, the Manager/Officer release rule, chase and close. Quotes are Y10. | — |
| Y10 | `quotations` | Quote intake and **AI Quotation Comparison**. | Y5, Y9 |
| Y11 | `purchase-orders` | Purchase orders — Ayush's half of the shared screen. | Y9 (the approval engine is built) |
| Y12 | `analytics` | **Dashboard** and **CEO Summary**. | most of the above — they read everyone's numbers |

Y1–Y5 have no blockers and can be done in any order. Y1–Y3 finish screens whose back end
is already most of the way there.

### Aarya
Vendor fields, the contractor kind and the **approval engine** are done. Next: Receive Material, invoices and GST
verification, bills and payables, party ledger and payments, service orders, bulk orders
and call-offs, inventory and assets, analytics and reports, past data and forecast, and the
delivery / GRN / invoices half of the shared purchase-order screen.

### Savitri
Material Master, Service Master (categories must match the 15 product and 12 service vendor
categories), Notification Center, and Project Teams once Ayush's `projects` module is in.

### Later pool (no owner yet)
AI Procurement Planner, Market Rate Intelligence, Negotiation & Auction, AI Procurement
Assistant.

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
