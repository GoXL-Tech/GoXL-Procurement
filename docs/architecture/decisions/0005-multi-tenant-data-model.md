# ADR-0005: Multi-tenant data model

**Status:** Proposed.

## Context
Buyers need isolated workspaces; vendors span buyers; three deployment models must run one
release artifact.

## Proposal
One database, one schema, shared tables, with a tenant column and PostgreSQL Row-Level
Security.

- Every buyer-owned table has `buyer_org_id NOT NULL`. Every vendor-owned table has
  `vendor_org_id NOT NULL`. Rows visible to both (RFQ invitations, quotations, POs,
  invoices) carry both.
- Tenant context is set per request from the authenticated session
  (`SET LOCAL app.org_id`, `app.org_kind`, `app.user_id`). No API accepts a tenant ID from
  the client.
- RLS policies on every tenant table are the second line of defence; the application's
  repository layer applies the same filter first. The application connects as a role that
  cannot bypass RLS. Migrations use a separate role.
- Background jobs carry the tenant ID in their payload, re-establish the context, and are
  rejected if it is absent.
- Files are stored under a tenant-prefixed key and served only through an authorising
  endpoint that issues short-lived signed URLs.
- A CI check fails if any table lacks a tenant column or an RLS policy unless it is on an
  explicit allow-list of platform tables.
- Project, department and site scope is enforced in the application layer on top of tenant
  isolation.

## Alternatives rejected
- **Schema per tenant:** migrations multiply with tenant count, and the cross-tenant vendor
  model becomes awkward.
- **Database per tenant:** strongest isolation but no shared vendor identity. It remains
  available operationally: a customer-hosted installation *is* a dedicated database
  running the same schema with one buyer.

## Consequences
- All modules' tables exist in every installation; entitlements gate access at run time
  (ADR-0010). There is no per-customer schema.
- Cross-tenant reporting for the platform operator needs a separate, audited path.
