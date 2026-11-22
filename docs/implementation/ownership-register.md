# Ownership register — Ayush / Aarya

Status: proposed for founder review (22 Nov 2026). Source: founder direction "Workstream A"
and the ownership decision of the same day. The Development Division Plan itself has not
been shared with the engineering side; this register records the decisions given in
conversation and must be reconciled with that plan when it is available.

## Rules
1. One owner per module. The owner writes its code, migrations, tests and docs.
2. Nobody edits another owner's module. Cross-module needs go through that module's
   published `public` interface, versioned events, or a change request to its owner.
3. **Ayush coordinates shared architecture**: module boundaries, integration contracts,
   platform modules and shared files (below). Contract changes are agreed by both owners.
4. Completed foundation work (PRs #1–#5) is preserved; nothing is recreated.

## Platform (always installed)

| Module | Owner | Status |
|---|---|---|
| core (tenancy, sessions, registry, outbox, SQL helpers) | Ayush (coordinator) | PR #2 |
| organisations | Ayush (coordinator) | PRs #2, #4 |
| audit | Ayush (coordinator) | PR #2 |
| entitlements | Ayush (coordinator) | PR #2 |
| jobs | Ayush (coordinator) | PR #2 |
| identity | Ayush (coordinator) | PR #3 |
| onboarding | Ayush (coordinator) | PR #4 |
| access (roles, permissions, scopes, Super Admin policy, recovery) | Ayush (coordinator) | PR #5 |
| org chart / team management | Ayush (coordinator) | PR 5b — foundation |
| workflow (approval engine) | Ayush (coordinator) | PR #6 — foundation |
| projects (projects, departments, members) | **Ayush** | Workstream A |
| documents | **Ayush**, consumed by both | Workstream A — shared platform |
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

## Not yet assigned (decision needed — see business-rule register BRG-O1)
Inventory & Assets, Bulk Orders & Call-offs, Service Orders & RA bills, Site Purchases,
Market Rate Intelligence, AI Procurement Planner, Tender & Project Plan screen,
Analytics / CEO Summary / Dashboards, Notifications, AI Procurement Assistant.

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
