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

# Phase 1 — detailed plan (approved 22 Nov 2026, with corrections)

Backend and infrastructure only; no frontend (no original source). Delivered as small PRs
into `main`, each stacked on the previous until merged. Each PR description repeats its
area report below and lists the tests actually executed.

| PR | Area | Status |
|---|---|---|
| 1 | Phase 0 corrections, decision register, this plan | in review (#1) |
| 2 | Foundation: repo skeleton, local dev environment, CI, migrations framework, tenancy + RLS, module registry with dependency closure, entitlement enforcement (HTTP + jobs), boundary checks, audit — with tenant-isolation, boundary and entitlement tests | in review (#2) |
| 3 | Identity: OTP (email + SMS ports), registration, sessions, password policy | planned |
| 4 | Organisations: buyer organisation, GoXL activation, company size, rule presets, business-model profiles, org chart designations | planned |
| 5 | Access control: 13 system roles, permissions from manifests, overrides, scopes; RBAC tests | planned |
| 6 | Approval engine foundation (ADR-0012) with founder seeds | planned |
| 7 | Vendors: global profile, Layer A verification, Layer B relationships, documents, encrypted bank details | planned |

Order follows the founder condition: tenant-isolation tests, module-boundary checks and
RBAC tests exist (PRs 2 and 5) before any business feature (PRs 6–7).

## Area reports

### PR 2 — Foundation
- **Scope:** `backend/` FastAPI application factory; settings; SQLAlchemy 2 async engine;
  Alembic with one branch per module; Docker Compose (PostgreSQL 16, Redis) and a
  no-Docker script for a local PostgreSQL; Makefile/uv commands; GitHub Actions CI
  (ruff, mypy strict, pytest with PostgreSQL service). Platform modules:
  `core.tenancy`, `core.entitlements` (manifest, registry, dependency closure, capability
  availability), `core.audit`, `core.jobs` (tenant- and entitlement-checked job runner).
  One reference optional module (`reference_items`, test-only) to prove enforcement.
- **Affected modules:** core infrastructure; `core.entitlements`; `core.audit`;
  `core.organisations` (minimal `organisations` table only, extended in PR 4).
- **Database:** `organisations` (id, kind, status), `modules`, `capabilities`,
  `packages`, `package_capabilities`, `organisation_entitlements`,
  `organisation_capability_settings`, `audit_events` (append-only), `outbox_events`;
  RLS on tenant tables; separate migration and application roles (application role cannot
  bypass RLS, cannot update/delete audit rows).
- **Security:** tenant context only from the authenticated principal; `SET LOCAL` per
  transaction; RLS as second line; 404 for unavailable capabilities; jobs re-check tenant
  and entitlement; audit immutability enforced by grants and a trigger.
- **Acceptance tests:** cross-tenant read/update/delete via API and direct SQL under the
  app role fail; tenant id supplied by the client is ignored; tables without RLS fail CI;
  dependency closure resolves and refuses removal of a depended-on capability; inactive
  workspace and no-package workspace get 404 on every module route; unentitled job is
  refused and audited; forbidden cross-module import fails the boundary check; a module
  writing another module's table fails the ownership check; audit rows cannot be updated
  or deleted by the app role.

### PR 3 — Identity
- **Scope:** OTP challenge/verify over provider-independent `EmailSender` and
  `SmsSender` ports; simulated providers marked and refused when `ENVIRONMENT=production`;
  registration start (verified contact → choose buyer or vendor); login, logout, sessions
  (opaque token, HttpOnly cookie, server-side store), Argon2id hashing, reset by link,
  rate limits and attempt limits.
- **Database:** `users`, `user_credentials`, `otp_challenges`, `sessions`,
  `password_reset_tokens`.
- **Security:** OTP hashed at rest, single use, expiry, attempt cap; no password ever
  returned; enumeration-safe responses; session rotation on login.
- **Acceptance tests:** AUTH-01…06; INT-01 (simulated provider refused in production).

### PR 4 — Organisations
- **Scope:** buyer organisation creation on registration, status `PENDING_ACTIVATION` →
  `ACTIVE` by Platform Administrator; `company_size` (wizard classification) and
  `rule_preset` as **separate fields** (D16 open); rule values (min quotes, stock guard,
  tolerance in basis points, non-L1 reason, GST hold); business-model profiles; org-chart
  designations as free titles.
- **Database:** `organisation_settings`, `rule_presets` (seeded), `business_model_profiles`
  (seeded), `org_designations`.
- **Security:** only Platform Administrator activates; Super Admin edits own organisation.
- **Acceptance tests:** REG-01, activation gate, preset application, BM-01…04 at API level.

### PR 5 — Access control
- **Scope:** 13 system roles; permission catalogue collected from manifests; role defaults;
  per-user overrides; project/department/site/store scopes; `/me/capabilities`.
- **Database:** `system_roles`, `permissions`, `role_permissions`, `user_roles`,
  `user_permission_overrides`, `user_scopes`.
- **Acceptance tests:** SEC-R01 matrix (role × permission × scope), override precedence,
  vendor sessions cannot reach buyer routes.

### PR 6 — Approval engine foundation
- Per ADR-0012. **Acceptance tests:** every seeded band boundary (at, below, above) per
  preset and ladder; requester skip; project-role step restriction; snapshot unaffected by
  later edits; reject/clarify/resubmit; incomplete ladder refuses amounts above its last
  band; outcome events emitted once.

### PR 7 — Vendors
- Per ADR-0004. **Acceptance tests:** REG-02/03, VEN-MB-01…05, Layer A suspension revokes
  eligibility everywhere, bank-detail access audited and restricted.

## Not in Phase 1
Frontend; procurement workflows beyond the approval engine; real GST/PAN/bank verification;
production deployment.
