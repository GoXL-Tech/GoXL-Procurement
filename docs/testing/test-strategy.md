# Test strategy and coverage plan

Status: plan. No tests exist yet; nothing below has been executed.

## Levels

| Level | Tool (proposed) | Runs | Gate |
|---|---|---|---|
| Unit (domain rules, money, ladders, match, landed cost) | pytest, table-driven | every commit | 100% of business rules in `business-rules.md` have at least one test |
| Integration (module + PostgreSQL with RLS) | pytest + testcontainers PostgreSQL | every commit | — |
| Architecture (import contracts, manifest schema, RLS coverage) | import-linter, custom pytest | every commit | zero violations |
| Contract (OpenAPI diff, event schemas) | schemathesis / snapshot | every PR | no unversioned breaking change |
| Security (cross-tenant, IDOR, entitlement tampering, vendor isolation) | pytest API suites | every PR | all pass; any failure is P0 |
| Package composition | pytest per package fixture | nightly + release | Customers A, B, C and full suite |
| E2E (real-user journeys) | Playwright | after frontend exists | journeys A–G |
| Visual regression | Playwright screenshots vs reference | after frontend exists, against original source | no unapproved diff |
| AI evaluation | golden set | per capability change | thresholds agreed with founder |

## Test users
One per designation (13) per test buyer, two buyers (A, B), one Platform Administrator,
three vendors (V1 approved by A only, V2 approved by A and B, V3 pending verification),
each vendor with an admin and an employee.

## Journey coverage (founder brief §15)

| Journey | Covered by | Earliest phase |
|---|---|---|
| A. Buyer end to end | E2E-01…14 (playbook) + stage tests per phase | API level from Phase 1, full by Phase 7 |
| B. Vendor | VEN-01…, E2E-06, E2E-09 | Phase 1 (registration) → Phase 7 |
| C. Multiple buyers | VEN-MB-01…05 | Phase 1 |
| D. Approval rules | APR-xx: every preset × every band boundary (at, just below, just above), project override, reject, clarify, resubmit, requester skipped, snapshot on change | Phase 2 |
| E. Financial controls | FIN-xx: L1/non-L1, justification, match tolerance boundaries, mismatch hold, override comment, GST hold, manual reconcile audit, UTR, bank match | Phases 5–7 |
| F. Business models | BM-xx: four profiles × terminology, visible modules, GC switch-offs, manufacturer substitution | Phase 2 |
| G. Module independence | MOD-xx: disable each optional module → routes 404, nav hidden, jobs refused, unrelated modules pass, data retained, re-enable restores | Phase 1 (registry), each module thereafter |

## Phase 1 test list (to be written with the code)

| ID | Test |
|---|---|
| AUTH-01…06 | OTP request/verify, attempt limit, expiry, login, logout, password reset; passwords never returned by any API |
| REG-01 | Buyer registration creates organisation, Super Admin, default settings |
| REG-02 | Vendor registration creates profile in Pending Verification; vendor can reach no buyer route |
| REG-03 | Duplicate GSTIN registration refused |
| SEC-T01…T07 | Buyer A cannot read/update/delete Buyer B data via id guessing, list filters, search, export, files, notifications, jobs |
| SEC-T02 | Tenant id in body/header/query is ignored |
| SEC-E01 | Unentitled capability → 404 for API and nav; tampered client flag has no effect |
| SEC-R01 | Role and scope enforcement (project, department, site) |
| SEC-A01 | Consequential actions produce audit events; audit rows cannot be updated |
| VEN-MB-01…05 | Platform verifies V2; A approves; B not yet → B cannot invite V2; A cannot see B's relationship; V2 sees separate contexts |
| PKG-01 | Package with dependency closure resolves; disabling a hard dependency is refused while dependants are enabled |
| MOD-01 | Reference module enabled for A, 404 for B |
| ARCH-01…03 | Import contracts, manifest validation, RLS coverage |

## Defect reporting
Format from the playbook §10 plus affected module and regression risk (founder brief §15).
Severity P0–P3 per playbook §9. Reports go in `docs/testing/test-reports/`.
