# Phase 0 discovery report — revision 2

Date: 22 Nov 2026. Supersedes revision 1 (21 Nov 2026).

Status: **Phase 0 documentation complete as far as the available material allows. Phase 0
exit gate not met** — the reference app source is still missing (M1) and the Phase 1
decisions in `open-decisions.md` are unconfirmed. **No application code exists.**

## 1. What was inspected

| Item | Result |
|---|---|
| Repository working tree | Contains only the documentation from revision 1 and the 40 screenshots. No source code, schema, tests, scripts or CI configuration. |
| Remote repository | `ayush-kumar-24/GoXL-Procurement` was briefly unreachable on 22 Nov; access restored the same day. Its only branch is `claude/exciting-wright-nmaspm`, so there is no base branch for pull requests (D28). |
| Session uploads | Re-checked. No new files since 21 Nov; no prototype source. |
| Execution brief | Read in full; now the requirements baseline pending D27. |
| Implementation plan, testing playbook, journey PDF (33 pp.), Screen Flow HTML, journey diagram | Re-read. Findings unchanged from revision 1 except where noted. |
| Reference screenshots | 40, desktop 1200×750. Re-inspected the finance and access-control screens. |

## 2. What is available

Written specifications for 22 screens and screenshots for 24 of the 37 screens now in the
inventory (including 3 new screens with no reference). See
`docs/product/screen-inventory.md`.

## 3. What is missing

Full list in `source-material-checklist.md`. Blocking:

- **M1 — reference app source.** The Screen Flow HTML is a slideshow of screenshots; it is
  not the app. Without the source there is no frontend technology to reuse, no tokens, no
  breakpoints, no approval default values and no behaviour for 11 screens.
- **M2 — PRD.** Cited by the plan, never supplied. Recommended: treat the execution brief as
  the baseline (D27).
- **M3 — Phase 1 decisions** (D02–D08, D20).

## 4. Confirmed decisions

From the product owner, 22 Nov 2026:

1. Buyers and vendors self-register (ADR-0002).
2. Vendors need approval by each buyer before procurement eligibility (ADR-0002, 0004).
3. Global vendor profile; independent buyer-specific relationships, many-to-many (ADR-0004).
4. Record payments; never initiate bank payments (ADR-0008).
5. Simulated integrations clearly marked and never shown as verified (ADR-0009).
6. One codebase, one frontend, independent modules, configured packages, modular monolith
   (ADR-0010).
7. Same frontend experience as the reference (ADR-0011).
8. AI never approves, awards, releases orders or pays.

## 5. Open decisions

28 entries in `open-decisions.md`, each with a recommended default and the phase it blocks.
The ones that block Phase 1:

| ID | Decision | Recommended default |
|---|---|---|
| D01 / D26 | Prototype source and frontend technology | — |
| D02 | Product name | Meridian Procurement Suite, configurable |
| D03 | Split Super Admin into Platform and Organisation Administrator | Yes |
| D04 | New buyer active immediately or after operator activation | After activation |
| D05 | Package for a new buyer | None until assigned |
| D06 / D07 | Verification channel and email provider | Email only; simulated adapter until chosen |
| D08 | SaaS hosting and database service | — |
| D20 | Module granularity | 38 modules for 70 capabilities |
| D27 | Execution brief as requirements baseline | Yes |

## 6. Module catalogue

All 70 capabilities in the brief are kept and mapped to 38 modules — 11 platform, 27
optional — in `docs/product/feature-catalogue.md`. Every item discovery found missing from
the first plan now has an owner:

| Item | Owner |
|---|---|
| Services and service orders | materials, requisitions, service_orders, grn |
| Contractor RA bills | service_orders |
| Party ledger, TDS, retention, payment tracking | payables |
| Bank-statement matching | bank_reconciliation |
| Company onboarding wizard | core.organisations |
| Small store items | requisitions |
| Site purchases | site_purchases |
| Business-model variants | core.organisations profile (ADR-0007) |

Why not 70 modules: several catalogue items are one aggregate seen from different sides;
splitting them would force cross-module table writes. Capabilities remain individually
sellable by feature flag (ADR-0010).

## 7. Recommended architecture

Summary of `docs/architecture/system-architecture.md` and ADR-0004, 0005, 0010:

- Modular monolith: FastAPI, SQLAlchemy 2, Alembic, PostgreSQL, worker with outbox (proposed;
  no existing code to conflict with).
- Shared schema with `buyer_org_id` / `vendor_org_id` on every tenant table and PostgreSQL
  RLS as a second line of defence. Tenant context from the session only.
- Vendors: global `organisations` + `vendor_profiles`; buyer-owned
  `buyer_vendor_relationships` and `vendor_approval_history`. Two status fields that never
  mix: global profile status and per-buyer relationship status.
- Access = entitlement ∩ organisation settings / business-model profile ∩ role and scope,
  enforced on every route, job and event; the frontend mirrors it.
- Every installation has every table; entitlement is a run-time gate.
- One release artifact for SaaS, customer-hosted and managed; differences are configuration.
- Frontend: undecided until M1 arrives (ADR-0011).

## 8. Risks and blockers

| Severity | Item | Status |
|---|---|---|
| Blocker | Reference app source missing (M1) | Unchanged |
| Medium | No `main` branch, so changes cannot be reviewed as pull requests (D28) | **New** |
| High | If the prototype is a single HTML file with inline script, "same frontend" means preserving markup and CSS while replacing the script layer — a controlled port that needs approval (ADR-0011) | New analysis |
| High | Self-registration adds public attack surface: abuse, fake vendors, GSTIN squatting | New (ADR-0002) |
| High | Vendor bank details held centrally for many buyers — a high-value target | New (ADR-0004) |
| High | All external integrations simulated; providers not chosen (ADR-0009) | Unchanged |
| High | Demo passwords in two committed screenshots (`01-sign-in.jpg`, `05-access-control.jpg`) | Unchanged; demo values, but the history keeps them if the repository is ever public |
| Medium | 11 screens and several tabs have no specification | Unchanged |
| Medium | Three configuration layers plus size presets must not multiply the test burden (ADR-0007) | Unchanged |
| Medium | Approval default values conflict between sources (ADR-0006) | Unchanged |
| Medium | Existing vendor lists need an import path into the global-profile model | New (ADR-0004) |
| Medium | Brief describes ~70 capabilities "complete, not MVP"; each needs a written requirement, and 9 have no reference at all | New |

## 9. Exact requirements before Phase 1

Phase 1 backend (auth, registration, organisations, tenancy, RBAC, audit, registry,
entitlements, migrations) can start when:

1. A `main` branch exists for pull-request review (D28).
2. D02, D03, D04, D05, D06, D20 and D27 are confirmed or the recommended defaults accepted.
3. D07 email provider chosen, or the simulated adapter accepted for Phase 1.

Phase 1 frontend shell additionally needs:

4. The reference app source (M1), and then D26.

## 10. Proposed implementation sequence

Within the brief's phases, the first slices in order:

| Step | Work | Exit check |
|---|---|---|
| 1.1 | Backend skeleton, CI, lint, type check, architecture tests (import contracts, manifest schema, RLS coverage) | CI green on an empty module |
| 1.2 | Tenancy, sessions, RLS, audit, outbox | Cross-tenant tests pass with two seeded tenants |
| 1.3 | Module registry, manifests, entitlements, dependency closure, `/me/capabilities` | A reference module enabled for one tenant, 404 for another (plan's Phase 1 gate) |
| 1.4 | Buyer and vendor registration, verification, organisation administrator | Registration E2E via API |
| 1.5 | Access control: 13 designations, permissions, scopes | Role and scope negative tests |
| 1.6 | Frontend shell from the reference source (after M1, D26) | Visual baseline approved at 1440×900 and 390×844 |
| 2.1 | vendors: profiles, relationships, approval, history | Multi-buyer vendor journey passes |
| 2.2 | materials, core.projects, departments, requisitions, workflow engine | Requisition → approval persists |
| 3+ | Sourcing, purchasing, finance, intelligence, packaging, hardening, as in the brief | Per-phase gates in the plan and playbook |

## Documents produced in this revision

- `docs/discovery/phase-0-report.md` (this file)
- `docs/discovery/source-material-checklist.md`
- `docs/discovery/open-decisions.md`
- `docs/discovery/traceability-matrix.md`
- `docs/product/screen-inventory.md`
- `docs/product/feature-catalogue.md`
- `docs/architecture/system-architecture.md`
- `docs/architecture/decisions/` — ADR-0001 to ADR-0011

The remaining documents in the brief's §17 structure (PRD, user journeys, test strategy,
operations) are not created yet: they would be empty or would duplicate the above until
Phase 1 starts. They will be added as their content exists.
