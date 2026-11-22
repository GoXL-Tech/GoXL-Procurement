# System architecture (initial, proposed)

Go Procurement Suite (GoXL). Status: proposed for Phase 1. Depends on ADR-0004, 0005,
0010 and 0011. Nothing here is implemented.

## 1. Shape

```
                 Browser (one frontend, one shell)
                 navigation + route guards fed by /me/capabilities
                                  │  HTTPS, typed API client
┌─────────────────────────────────▼──────────────────────────────────────┐
│ API (FastAPI) — one deployable                                         │
│  request pipeline: authenticate → set tenant context → entitlement     │
│                    → permission → scope → handler → audit              │
│                                                                        │
│  platform: identity · organisations · access · projects · entitlements │
│            audit · notifications · workflow · documents · ai_gateway   │
│            admin                                                       │
│  modules:  27 optional modules, each: manifest, api, service, domain,  │
│            repository (private), events, migrations, tests             │
│  integrations (ports + adapters, simulated adapters marked)            │
└───────┬───────────────────────┬────────────────────────┬───────────────┘
        │                       │                        │
  PostgreSQL (RLS)      Worker (outbox relay,      Object storage
  one schema            jobs, AI calls)            (S3-compatible)
                         Redis (queue, cache)
```

## 2. Proposed repository layout

```
backend/
  app/
    main.py                 # app factory; mounts routers of entitled modules
    core/                   # config, security, tenancy, db, events, errors
    platform/<module>/      # 11 platform modules
    modules/<module>/       # 27 optional modules
      manifest.yaml
      api.py                # routes; every route declares capability + permission
      service.py            # public application service (the only importable surface)
      contracts.py          # public DTOs and event schemas, versioned
      domain/               # entities, rules, state machines — private
      repository.py         # private
      migrations/           # this module's Alembic branch
      tests/
    integrations/<port>/    # adapters: real + simulated
  tests/
    architecture/           # import contracts, manifest checks, RLS coverage
    packages/               # package-composition suites
    security/               # cross-tenant, IDOR, entitlement tampering
frontend/                   # blocked: technology decided after source inspection
docs/
```

Rule: code outside `modules/x` may import only `modules/x/service.py` and
`modules/x/contracts.py`, and only if `x` is a declared dependency.

## 3. Request pipeline

1. Authenticate (session cookie, HttpOnly, SameSite; or short-lived token for API clients).
2. Load principal: user, organisation, organisation kind, roles, scopes.
3. Open transaction; `SET LOCAL` tenant variables for RLS.
4. Check the route's capability is entitled for the organisation **and** visible under its
   settings (ADR-0007). Fail closed with 404 for unentitled capabilities, so module
   existence is not disclosed.
5. Check permission and project/department/site scope.
6. Run the handler. Write domain events to the outbox in the same transaction.
7. Write audit records for consequential actions in the same transaction.

The same checks run in workers before processing a job or event.

## 4. Vendor access path

A vendor user's session carries `org_kind = vendor`. Vendor-facing routes live in
`vendor_portal` and query only rows where `vendor_org_id` matches **and** the vendor is
platform-verified (Layer A `APPROVED`) **and** the relationship with that row's buyer is
`APPROVED` **and** the row is addressed to this vendor (invitation, order, invoice). Buyer routes are unreachable for vendor sessions regardless of permission.

## 5. Money and calculation

Integer paise for amounts, `NUMERIC` for quantities and rates with declared precision,
explicit rounding rules per document type, GST split (IGST versus CGST+SGST) by place of
supply. All landed-cost, match-tolerance and band-selection arithmetic lives in pure
functions with table-driven tests. AI output may annotate, never compute, these values.

## 6. Deployment models

One container image set and one migration chain for all three:

| | SaaS | Customer-hosted | Managed enterprise |
|---|---|---|---|
| Tenants | many buyers | one buyer | one buyer |
| Public buyer sign-up | configurable | off | off |
| Vendor sign-up | on | on | on |
| Operated by | provider | customer | provider on customer infrastructure |
| Licence / entitlements | platform admin | signed licence file | signed licence file |

Differences are configuration only.

## 7. Not decided here

Frontend framework (ADR-0011), integration providers (ADR-0009), hosting platform, identity
provider / SSO, observability stack.
