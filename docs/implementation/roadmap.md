# Roadmap and Phase 1 implementation plan

Phases follow founder brief v2.0 §14. Each phase ends at a gate; no phase starts with
open P0/P1 defects in the previous one.

| Phase | Scope | Gate |
|---|---|---|
| 0 | Founder requirement reconciliation (this documentation) | Founder approves report and Phase 1 plan |
| 1 | Platform foundation | Platform tests green; two-tenant isolation proven; vendor two-layer flow via API |
| 2 | Company configuration | Wizard, presets, ladders, access control via API; journeys D and F at API level |
| 3 | Project and CAPEX | Project setup incl. BOQ import; masters |
| 4 | Requisitions and approvals | Requisition → approval inbox → Submitted; planner |
| 5 | Sourcing | RFQ → quotes → comparison → negotiation → award |
| 6 | Purchasing and delivery | PO, service orders, challan, GRN, stock |
| 7 | Finance | Match, GST, bills, ledger, payment recording, bank match |
| 8 | Intelligence and production | Dashboards, analytics, assistant, hardening, deployment |

Frontend work starts when the original application source is supplied and D26 is decided;
it then runs alongside the backend phases against the API contracts.

---

# Phase 1 — detailed plan (awaiting approval)

## Scope
Backend and infrastructure only. No frontend (founder brief §11).

## Work packages, in order

| # | Package | Owning module(s) | Main deliverables | DB impact | Tests |
|---|---|---|---|---|---|
| 1.1 | Repository skeleton and CI | — | `backend/` FastAPI app factory, settings, Docker Compose (PostgreSQL, Redis), ruff, mypy strict, pytest, import-linter, GitHub Actions workflow | Alembic environment, empty | CI runs lint, types, tests |
| 1.2 | Module framework | core.entitlements | Manifest schema and loader, registry, dependency resolver, router mounting, capability decorator on routes | `modules`, `capabilities` | ARCH-01…03, PKG-01 |
| 1.3 | Tenancy and persistence | core | Session-derived tenant context, `SET LOCAL` per transaction, RLS policies, app vs migration DB roles, RLS-coverage CI check, outbox and idempotency tables | `organisations`, infra tables | SEC-T01…T07 |
| 1.4 | Audit | core.audit | Append-only audit writer used by all modules | `audit_events` | SEC-A01 |
| 1.5 | Identity | core.identity | OTP (email; SMS via adapter), registration, login, sessions (HttpOnly cookie), password hashing (Argon2id), reset, rate limits | identity tables | AUTH-01…06 |
| 1.6 | Organisations | core.organisations | Buyer organisation, settings, seeded size presets and business-model profiles (founder values), designation labels | org tables, seeds | REG-01, BM-01 |
| 1.7 | Access control | core.access | 13 designations, permission catalogue from manifests, overrides, project/department/site/store scopes, `/me/capabilities` | access tables | SEC-R01 |
| 1.8 | Entitlements and packages | core.entitlements | Packages, organisation entitlements, licence-file loader (single-tenant), effective capability computation (entitlement ∩ configuration ∩ permission) | entitlement tables | SEC-E01, MOD-01 |
| 1.9 | Vendor foundation | vendors | Vendor registration, profile, documents (via core.documents), bank details (encrypted), Layer A verification by Platform Administrator, Layer B relationships with history | vendor tables | REG-02, REG-03, VEN-MB-01…05 |
| 1.10 | Documents | core.documents | Upload with type/size validation, storage adapter (local + S3-compatible), signed URLs | `documents` | SEC-F01 (private file access) |
| 1.11 | Integration ports | integrations | Email, SMS, GSTIN/PAN verification ports with simulated adapters marked; production guard | — | INT-01 (simulated adapter refused in production) |

Approval workflow engine, projects and the company wizard are Phase 2 (founder order);
Phase 1 seeds the presets and profiles they will use.

## Security implications
Public registration endpoints; OTP abuse; encrypted bank data and key management;
RLS correctness; session handling. Each has tests in the list above.

## What Phase 1 will not claim
No UI, no visual parity, no procurement workflow, no real GST/PAN/bank verification
(simulated adapters, clearly marked), no production deployment.

## Decisions needed to start Phase 1
D03b, D04, D05, D06/D07, D08 (only for deployment, not for coding), D20, D27 — see
`docs/discovery/open-decisions.md`. Recommended defaults exist for all except D08.
