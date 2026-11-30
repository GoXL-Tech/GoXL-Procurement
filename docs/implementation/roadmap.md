# Roadmap and Phase 1 implementation plan

> **Updated 30 Nov 2026:** the two-workstream split of 22 Nov (ADR-0015) has been replaced
> by the three-person **screen** split of 26 Nov (ADR-0017, `team-task-split.pdf`). The
> phase order below is unchanged — only who builds each piece has changed. The authoritative
> work order is `pr-sequence-and-branches.md`; owners are in `ownership-register.md`.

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
| 3 | Identity: OTP (email + SMS ports), signup tickets, sessions, password reset, password policy | in review (#3) |
| 4 | Organisations and buyer registration: GoXL activation, company size and rule preset (separate), business-model profiles | in review (#4) |
| 5 | Access control: roles, permissions (deny by default), overrides, company defaults, inheritance, scopes, initial Super Admin bootstrap; RBAC tests | in review (#5) |
| 5b | Org chart (wizard step 3), user invitations | planned |
| 6 | Approval engine foundation (ADR-0012) with founder seeds | planned |
| 7 | Vendors: global profile, Layer A verification, Layer B relationships, documents, encrypted bank details | **Aarya's workstream** (ADR-0015) |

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
- **Scope:** platform module `identity`.
  - OTP sign-up verification over provider-independent `EmailSender` / `SmsSender` ports
    (`app/integrations/messaging`). Only a *simulated* adapter exists until providers are
    chosen (D07); every simulated message is tagged `simulated=True`, logged with a
    `[SIMULATED]` prefix, and the application **refuses to start** in production with a
    simulated provider or the development secret key.
  - Verified contact → short-lived single-use *signup ticket*, consumed by buyer
    registration (PR 4) and vendor registration (PR 7). PR 3 creates no organisations.
  - Password login (Argon2id), opaque session tokens (HttpOnly, SameSite=Lax, Secure
    outside dev/test cookie, or Bearer header), logout, password reset by single-use link,
    session revocation on reset.
  - `SessionAuthenticator` replaces the reject-all authenticator. Permissions stay empty
    until RBAC (PR 5) supplies a resolver.
- **Affected modules:** new `identity`; `app/integrations/messaging`; `app.main` (wiring,
  start-up guards). No changes to other modules.
- **Database:** `users`, `user_credentials`, `sessions`, `password_reset_tokens`
  (tenant tables, RLS), `otp_challenges` (pre-tenant, RLS with no app policies — reachable
  only through functions). Pre-authentication lookups (find login by identifier, resolve
  session, OTP create/verify, ticket and reset-token consumption) are narrow
  `SECURITY DEFINER` functions with fixed `search_path`, executable only by `goxl_app`, so
  the app role never gets cross-tenant read access to identity tables.
- **Security:** OTP codes and tokens stored only as HMAC/SHA-256 hashes; OTP 10-minute
  expiry, 5 verify attempts, 5 requests per destination per hour; login lockout after 10
  failures for 15 minutes; generic responses (no account enumeration); session rotation
  on login; CSRF guard for cookie-authenticated unsafe requests (custom header required);
  password policy (12–128 chars, must not contain the identifier). Per-IP rate limiting is
  left to the edge proxy and noted for deployment.
- **Acceptance tests:** OTP request/verify happy path; wrong code counts attempts and locks
  after 5; expired code refused; per-destination request limit; ticket single-use and
  expiry; login success sets a session that authenticates; wrong password and unknown
  user give the same response; lockout; disabled user cannot log in or use an existing
  session; logout revokes; password reset revokes all sessions and is single-use; CSRF
  guard; passwords and hashes never appear in any response; simulated provider and dev
  secret refused in production; identity tables unreadable across tenants and directly.

### PR 4 — Organisations and buyer registration
- **Scope:**
  - Buyer self-registration (`POST /register/buyer`) consuming the signup ticket from PR 3:
    creates the organisation in `pending_activation`, its company profile (wizard step 2
    fields), default settings and the registering user. Orchestrated by a new platform
    module `onboarding` (owns no tables) because identity already depends on
    organisations; putting registration in either would create a cycle.
  - Company-size suggestion from employee count (wizard step 1). Reference thresholds are
    approximate ("up to ~50", "~50–500", "500+"): implemented as ≤50 small, 51–500 medium,
    >500 large, and only as a *suggestion* the registrant can change.
  - `company_size` and `rule_preset` stored as **separate fields**. Registration does not
    set a rule preset (D16 open); the Super Admin chooses one explicitly. Applying a preset
    copies its rule values (min quotations, stock guard, match tolerance) into the
    organisation's rules; approval ladders follow in PR 6.
  - Business-model profiles seeded (EPC, Civil, Manufacturer, General contractor) with only
    the documented differences: GC hides Market Rate Intelligence and Negotiation; the
    manufacturer label "Capex Approval and Plan"; everything else unknown is left empty.
    Hidden modules are honoured by the entitlement guard (entitlement ∩ configuration).
  - GoXL activation, suspension and reinstatement by the Platform Administrator.
  - GSTIN and PAN: format validation only, recorded as `not_verified` (D22).
- **Moved to PR 5:** the org chart (wizard step 3) — it assigns system roles, which the
  access-control module owns.
- **Affected modules:** `organisations` (new tables, API), new `onboarding`,
  `entitlements` (reads hidden modules through `organisations.public`).
- **Database:** `organisation_profiles`, `organisation_settings` (tenant, RLS);
  `rule_presets`, `business_model_profiles` (seeded catalogues, read-only to the app role);
  `organisations_register()` SECURITY DEFINER function — the only way to create an
  organisation outside the platform context, and only as `pending_activation`.
- **Security:** registration requires a verified, unused signup ticket; one buyer
  organisation per GSTIN; a new workspace has no capabilities until GoXL activates it and
  assigns a package (approved decisions 3 and 4); only the platform context changes
  status; every status change and registration audited.
- **Acceptance tests:** registration happy path; ticket required and single-use;
  duplicate GSTIN; invalid GSTIN/PAN and PAN–GSTIN mismatch; new org pending with no
  capabilities until activated and entitled; activation/suspension only by platform with
  permission, audited; size suggestion boundaries; size and preset independent; preset
  application copies the documented rule values; GC profile hides its modules through the
  entitlement guard; tenant cannot read another organisation's profile or settings.

### PR 5 — Access control and initial Super Admin (founder direction 22 Nov: option 2)
- **Scope:** platform module `access`.
  - **Five separate concepts:** organisational designation (org-chart title, PR 5b), system
    role (13 reference roles + provider `platform_administrator`), permission (declared in
    module manifests), approval authority (workflow, PR 6), scope (project / department /
    site / store).
  - **Deny by default.** Seeded role defaults are only the documented ones: Platform
    Administrator → `organisations.manage`, `entitlements.manage`,
    `access.assign_initial_admin`; Super Admin → `organisations.configure`,
    `access.manage` (JM p.5 "manages access"). Vendor-relationship approval is added with
    the vendors module (PR 7). Every other role starts with no permissions.
  - **Resolution:** union over the user's roles (plus roles they inherit, only where an
    organisation explicitly configures inheritance) of global defaults adjusted by
    company-specific designation defaults; then per-user overrides, where deny beats grant.
    Platform-only permissions are never effective in a buyer organisation.
  - **Scopes:** deny by default; Super Admin covers the whole organisation (documented);
    everyone else only what is assigned.
  - **Initial Super Admin bootstrap:** registration grants nothing. GoXL activation now
    *requires* the Platform Administrator to name the initial Super Admin from the
    organisation's own active, contact-verified users; assignment and activation happen in
    one transaction, so an organisation can never be active without one. The platform can
    do this only once. **Revised 22 Nov (founder):** after activation, existing Super
    Admins appoint further Super Admins; only Super Admins can appoint, remove, disable or
    enable Super Admins; the last *active* Super Admin can never be removed or disabled
    (service + database, serialised by a per-organisation lock); user enable/disable moved
    into PR 5 from 5b; recovery procedure per ADR-0014.
  - **Escalation guards:** `access.manage` required; nobody changes their own roles,
    overrides or scopes; you can grant only permissions you hold yourself and assign only
    roles whose permissions you hold; platform-only permissions cannot be granted in a
    tenant; removing the last Super Admin is refused (service check under an
    organisation lock, plus a deferred database constraint trigger).
  - **Audit:** every role, override, designation-default, inheritance, scope and bootstrap
    change, with before/after.
  - **Permission-gap register** (`docs/founder-requirements/permission-gap-register.md`).
- **Moved to PR 5b (before PR 6):** org chart (wizard step 3) and user invitations with a
  set-password link. (Enable/disable moved back into PR 5 with the founder correction.)
- **Affected modules:** new `access`; `onboarding` (activation endpoint with initial Super
  Admin); `organisations` (activate route removed, suspend/reinstate stay);
  `identity` (permission resolver hook, platform-facing user listing function); `app.cli`
  (bootstrap the first Platform Administrator).
- **Database:** `system_roles` (seeded catalogue), `role_default_permissions` (seeded,
  documented only), `user_roles`, `org_role_permissions`, `org_role_inheritance`,
  `user_permission_overrides`, `user_scopes` — tenant tables with RLS;
  `access_assign_initial_super_admin()` and `identity_org_users_brief()` SECURITY DEFINER
  functions; constraint trigger keeping ≥1 Super Admin in active organisations.
- **Acceptance tests:** initial Super Admin assignment (required, eligible users only,
  once only, audited); platform cannot read buyer-private data; Super Admin cannot reach
  another organisation; vendor cannot reach buyer administration; overrides (grant, deny
  wins); company designation defaults; explicit inheritance only, no cycles; scopes deny by
  default; escalation attempts (self-change, granting unheld permissions, assigning
  stronger roles, platform-only permissions, removing the last Super Admin, concurrent
  removal); audit history for each change.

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
