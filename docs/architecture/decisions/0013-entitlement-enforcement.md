# ADR-0013: Entitlement enforcement and module boundaries

**Status:** Accepted for Phase 1 (founder review conditions 5 and 6, 22 Nov 2026).

## Enforcement — server-side, everywhere
A capability is **available** to an organisation only if:
1. it is in the organisation's entitlements (package assigned by a Platform Administrator,
   or a signed licence on a single-tenant install), **and**
2. every hard dependency of its module is also available (dependency closure), **and**
3. the organisation has not switched it off (rule preset / business-model profile /
   Super Admin), **and**
4. the buyer workspace is active (GoXL activation; new workspaces have no capabilities).

Checked at:
- **HTTP:** every route declares `capability` and `permission`; a FastAPI dependency
  rejects unavailable capabilities with 404 (existence not disclosed) and missing
  permission with 403.
- **Background jobs and event consumers:** the job envelope carries organisation id and
  capability; the worker re-establishes tenant context and re-checks availability before
  running. Unavailable → the job is dropped and audited, not retried.
- **Service layer:** public application services of a module check availability when
  called from another module, so an entitled module cannot reach a non-entitled one
  indirectly.
- **Frontend:** renders navigation from `/me/capabilities`; never the source of truth.

Assigning a package resolves dependency closure; removing a capability that another
available capability hard-depends on is refused.

## Module boundaries
- Each module owns its tables (declared in its manifest). Only the owning module's
  repository may write them; other modules use its public service or events.
- Allowed imports: `app.core.*`, `app.platform.<m>.public` / `app.modules.<m>.public` of a
  declared dependency. Enforced by import-linter contracts generated from manifests and a
  pytest check in CI.
- A CI test parses every module's SQL (SQLAlchemy metadata) and fails if a module's
  repository references a table it does not own.
- Every tenant table must have RLS (CI check); an allow-list covers platform tables.
