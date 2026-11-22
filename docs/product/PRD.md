# Go Procurement Suite — Product Requirements (baseline)

Version 0.3, 22 Nov 2026. Derived from founder brief v2.0 and the journey PDF of 17 Nov 2026.
This document is an index over the detailed founder requirements; it adds no rules.

## 1. Product
Go Procurement Suite, by GoXL Consulting Solutions Pvt. Ltd. — *Clarity Before Action*.
End-to-end procurement for project-driven buyers (EPC, civil, manufacturer, general
contractor) and their vendors, from registration to payment recording. Meridian is the
example buyer.

## 2. Users
13 designations plus a provider Platform Administrator —
`docs/founder-requirements/role-permissions.md`.

## 3. Journey
Six stages — `docs/founder-requirements/six-stage-journey.md`.

## 4. Functional requirements
- 22 specified screens — `docs/founder-requirements/screen-specifications.md`.
- 11 named, unspecified screens — `docs/product/screen-inventory.md` (require founder input).
- Business rules BR-001…BR-905 — `docs/founder-requirements/business-rules.md`.
- Approval ladders and presets — `docs/founder-requirements/approval-matrix.md`.
- Business-model behaviour — `docs/founder-requirements/business-model-variations.md`.
- Vendor two-layer approval — ADR-0004.
- Capabilities and modules — `docs/product/feature-catalogue.md`.

## 5. Non-functional requirements
- **Security and isolation:** organisation isolation, global vendor identity with isolated
  buyer relationships, project/department/site scopes, private documents, tenant-scoped
  jobs, reports and exports, audit of consequential actions (founder §12; ADR-0005).
- **Modularity:** one codebase, one frontend, capabilities licensable per customer; disabling
  a capability blocks it everywhere and harms nothing else (ADR-0010).
- **AI:** five intervention points, provenance, human review, never authoritative for money
  or approvals (`docs/architecture/ai-architecture.md`).
- **Integrations:** behind ports; simulated adapters visibly marked and refused in
  production (ADR-0009).
- **Payments:** recorded, never initiated (ADR-0008).
- **Frontend:** same experience as the founder's reference application; built from its
  original source when supplied, not from screenshots (ADR-0011).
- **Deployment:** SaaS, customer-hosted, managed — one release artifact.

## 6. Release criteria
Testing playbook §9 (P0/P1 closed, mandatory E2E and security suites green, no critical
visual regression, migration rollback and backup restore tested, monitoring active,
known limitations documented, founder sign-off on pilot UAT). Test plan:
`docs/testing/test-strategy.md`.

## 7. Out of scope (by decision)
Bank payment initiation (ADR-0008); microservices; per-customer forks; AI approvals.

## 8. Open items
`docs/discovery/open-decisions.md`.
