# PR sequence and branch strategy

Status: updated 30 Nov 2026 for the three-person screen split (ADR-0017,
`docs/implementation/team-task-split.pdf`). Owners are in `ownership-register.md`.

## Current state (honest, checked 30 Nov 2026)

- **PRs #1–#18 are merged into `main`.** `main` has the platform foundation (core,
  organisations, audit, entitlements, jobs, identity, onboarding, access, documents) and
  Aarya's `vendors` module up to the GSTIN / PAN check.
- **PRs #19–#24 were merged into the session branch
  `claude/exciting-wright-nmaspm`, not into `main`.** `main` is therefore **17 commits
  behind** and is missing: vendor team and applications, the front-end prototype
  (`frontend/prototype/`), the screen-flow reference, the prototype-to-back-end fit check,
  the 25 Nov ownership record, and the vendor profile extras (contractor kind, operating
  areas, past experience, delivery mode, vendor since).
- **Action needed:** open a pull request from `claude/exciting-wright-nmaspm` into `main`
  so that work lands where everyone branches from. Until that is done, anyone starting a
  branch from `main` will not have the prototype or the fit check, and will re-create work.
- No module of Ayush's exists in `backend/app/modules/` yet; only `vendors` (Aarya's) does.

## Order (by screen owner, after the 26 Nov split)

Three people now work in parallel. The only hard ordering left is between modules that
depend on each other.

### Ayush

| Step | Branch label | Contents | Blocked by |
|---|---|---|---|
| Y1 | `users-and-access` | List users of my company; invite / create a user (set-password link, never a shown password). Completes **Users & Access Control**. | nothing — `access` and `identity` are built |
| Y2 | `org-chart` | Org chart / team management (wizard step 3). Completes **Company Registration & Org Chart**. | nothing |
| Y3 | `org-setup-gaps` | Stock guard "off", the CAPEX-justification rule, modules on / off per company, renaming designations. Completes **Organisation Setup & Rules**. | nothing |
| Y4 | `projects` | `projects` platform module: projects, departments, members. Unblocks **Department Views** and **Projects & Budget**, and Savitri's **Project Teams**. | nothing |
| Y5 | `ai-gateway` | `ai_gateway` platform module (simulated provider labelled, refused in production) and the deterministic parsing library. | nothing |
| Y6 | `capex` | CAPEX drafts, step 1, BOQ import; **Project & CAPEX Setup**. | Y4; Savitri's `materials` / `services` (O-3) |
| Y7 | `tender-plan` | Tender documents and extraction review. **Tender & Project Plan**. | Y4, Y5, `documents` (built) |
| Y8 | `requisitions` | **Material Requisitions**. | Aarya's approval engine; Savitri's masters |
| Y9 | `rfq` | **RFQ Management**, using `vendors.public.eligible_vendors` (ready). | Y4, Y8 |
| Y10 | `quotations` | Quote intake and **AI Quotation Comparison**. | Y5, Y9 |
| Y11 | `purchase-orders` | Purchase orders — Ayush's half of the shared screen. | Y9, approval engine |
| Y12 | `analytics` | **Dashboard** and **CEO Summary**. | most of the above — they read everyone's numbers |

Y1–Y5 have no blockers and can be done in any order. Y1–Y3 finish screens whose back end
is already most of the way there.

### Aarya
Vendor fields and the contractor kind; then the **approval engine** (Ayush's requisitions,
POs and CAPEX, and her own bills, all wait on it); then Receive Material, invoices and GST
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
