# API contract outline

Status: outline for review. REST + JSON under `/api/v1`, OpenAPI generated from typed
Pydantic models; one router per module. Every route declares its capability and
permission. Tenant is never a path or body parameter — it comes from the session.

## Phase 1 (platform)

| Method & path | Purpose | Who |
|---|---|---|
| POST `/auth/otp/request`, `/auth/otp/verify` | Email or mobile OTP | public |
| POST `/auth/register/buyer` | Create buyer organisation + Super Admin (after OTP) | public |
| POST `/auth/register/vendor` | Create vendor organisation + profile (Pending Verification) | public |
| POST `/auth/login`, `/auth/logout`; POST `/auth/password/reset` | Sessions | public / user |
| GET `/me`, GET `/me/capabilities` | Principal, effective navigation, permissions, labels | user |
| GET/PATCH `/organisation`; `/organisation/settings`; POST `/organisation/presets/{id}/apply` | Wizard data, rules, presets | Super Admin |
| GET/POST/PATCH `/access/users`, `/access/users/{id}/scopes`, `/access/users/{id}/reset-to-default`; GET `/access/designations` | Access Control | Super Admin |
| GET/POST/PATCH `/projects`, `/projects/{id}/sites`, `/stores`, `/departments`, `/members` | Projects, teams | Super Admin |
| GET/PUT `/workflows/{ladder}` (+ `?project_id=`) | Approval Workflow Setup | Super Admin |
| GET `/approvals/inbox`; POST `/approvals/{id}/approve \| reject \| clarify \| resubmit` | Approval actions | approvers |
| GET `/audit` | Audit search, scoped | Super Admin |
| GET/PATCH `/vendor/profile`, POST `/vendor/documents`, `/vendor/bank-accounts` | Vendor's own profile | vendor |
| GET `/platform/vendors?status=`; POST `/platform/vendors/{id}/verify \| suspend \| blacklist \| reinstate` | Layer A verification | Platform Admin |
| GET/POST `/vendors/relationships`; POST `/vendors/relationships/{id}/approve \| reject \| request-info \| suspend \| deactivate` | Layer B | buyer |
| GET/POST `/platform/organisations`, `/platform/packages`, `/platform/organisations/{id}/entitlements` | Activation, packages | Platform Admin |

## Later phases (prefixes)
`/materials`, `/services`, `/capex`, `/tender`, `/planner`, `/requisitions`, `/rfqs`,
`/comparisons`, `/negotiations`, `/purchase-orders`, `/bulk-orders`, `/service-orders`,
`/deliveries`, `/grns`, `/site-purchases`, `/inventory`, `/assets`, `/invoices`, `/gst`,
`/bills`, `/ledger`, `/payments`, `/bank-statements`, `/analytics`, `/assistant`.
Vendor-facing: `/portal/*` (buyer context selected by `X-Buyer-Context` header, validated
against an approved relationship).

## Conventions
- Errors: RFC 9457 problem+json. Unentitled capability → 404; insufficient permission →
  403; validation → 422.
- Idempotency-Key header required on quotation submit, PO issue, payment record, GRN.
- Optimistic concurrency via `version` on approvals, POs, invoices.
- Pagination: cursor-based; exports are async jobs, tenant-scoped.
- Money fields: integer paise plus currency; rates as decimal strings.
