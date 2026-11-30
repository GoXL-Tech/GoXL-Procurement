# Ownership register — Ayush / Aarya

Status: proposed for founder review (22 Nov 2026). Source: founder direction "Workstream A"
and the ownership decision of the same day. The Development Division Plan itself has not
been shared with the engineering side; this register records the decisions given in
conversation and must be reconciled with that plan when it is available.

## Rules
1. One owner per module. The owner writes its code, migrations, tests and docs.
2. Nobody edits another owner's *business* module. Cross-module needs go through that
   module's published `public` interface, versioned events, or a change request to its
   owner.
3. **Platform modules are shared by Ayush and Aarya** (decision of 24 Nov 2026, Aarya:
   "it will not only belong to Ayush but to Aarya also"). Either may change them; changes
   are additive where possible, made in small separate commits, and the other owner is
   told. Ayush still coordinates module boundaries and integration contracts; contract
   changes are agreed by both owners.
4. The automated module-boundary checks (`tests/test_boundaries.py`) stay in force for
   everyone: they decide which *code* may touch which tables, independently of who owns
   the code.
5. Completed foundation work (PRs #1–#5) is preserved; nothing is recreated.

## Platform (always installed)

| Module | Owner | Status |
|---|---|---|
| core (tenancy, sessions, registry, outbox, SQL helpers) | Ayush + Aarya (shared) | PR #2 |
| organisations | Ayush + Aarya (shared) | PRs #2, #4 |
| audit | Ayush + Aarya (shared) | PR #2 |
| entitlements | Ayush + Aarya (shared) | PR #2 |
| jobs | Ayush + Aarya (shared) | PR #2 |
| identity | Ayush + Aarya (shared) | PR #3 |
| onboarding | Ayush + Aarya (shared) | PR #4 |
| access (roles, permissions, scopes, Super Admin policy, recovery) | Ayush + Aarya (shared) | PR #5 |
| org chart / team management | **Aarya** (decision 25 Nov 2026) | PR 5b — foundation |
| workflow (approval engine) | **Aarya** (decision 25 Nov 2026) | Built 30 Nov 2026 — engine, rules, setup (`module-specifications/workflow.md`) |
| projects (projects, departments, members) | **Ayush** | Workstream A |
| documents | Ayush + Aarya (shared), consumed by both | Built by Aarya 25 Nov 2026 (Ayush informed) |
| ai_gateway | **Ayush**, consumed by both | Workstream A — shared platform |

## Optional (licensable) business modules

| Module | Owner | Workstream |
|---|---|---|
| capex (project setup wizard, BOQ, CAPEX plan, allocations, calendar, tender extraction review) | Ayush | A |
| materials (Material Master) | Ayush | A |
| services (Service Master) | Ayush | A |
| requisitions (material, service, small store items) | Ayush | A |
| rfq (RFQ management) | Ayush | A |
| quotations (quote intake, comparison) | Ayush — part of "RFQ & Sourcing" | A |
| negotiation (negotiation & reverse auction) | Ayush | A |
| purchase_orders | Ayush | A |
| vendors (global profile, Layer A verification, Layer B relationships) | **Aarya** | B — PR #7 |
| vendor_portal | **Aarya** | B |
| delivery / grn | **Aarya** | B |
| invoices / gst | **Aarya** | B |
| payables (bills, party ledger, payments, TDS, retention) and bank_reconciliation | **Aarya** | B ("Finance/Ledger") |

## Previously unassigned (decided 25 Nov 2026, Aarya)
Everything that is not Ayush's is built by Aarya. Aarya: Inventory & Assets, Bulk Orders &
Call-offs, Service Orders & RA bills, Site Purchases, Market Rate Intelligence, AI
Procurement Planner, Analytics / CEO Summary / Dashboards, Notifications. Ayush (part of
his 12 screens): Tender & Project Plan screen (capex), AI Procurement Assistant
(ai_gateway). This closes BRG-O1.

## Shared files (coordinated by Ayush; change by small, separate commits)

| File | Why shared | Rule |
|---|---|---|
| `backend/app/main.py` (`PLATFORM_PACKAGES`, `OPTIONAL_PACKAGES`) | registers modules | each PR adds only its own line |
| `backend/alembic.ini` (`version_locations`) | lists migration folders | each PR adds only its own line |
| `backend/tests/conftest.py`, `tests/architecture.py` | shared harness | changes reviewed by both owners |
| `docs/architecture/*`, `docs/implementation/roadmap.md`, registers | shared truth | owner of the change updates; coordinator reviews |

Proposal for the coordinator (foundation, needs approval): discover modules and migration
folders from manifests instead of the two hand-edited lists, removing the main merge-
conflict hotspot between workstreams.
