# ADR-0010: Module boundaries, dependencies and packaging

**Status:** Principle accepted (one codebase, independent modules, configured packages).
Granularity and mechanisms proposed.

## Decisions proposed
1. **Modular monolith**, one deployable, one release artifact for all customers and all
   three deployment models.
2. **38 modules, 70 capabilities.** 11 platform modules always present; 27 optional
   modules. The mapping is in `docs/product/feature-catalogue.md`. A package is a set of
   capabilities; the registry resolves it to modules.
3. **Manifest per module** (machine-readable): id, name, version, hard dependencies,
   optional integrations, capabilities and feature flags, permissions, API prefix, owned
   tables, events published and consumed, navigation entries, configuration schema, AI
   capabilities requested, documentation path.
4. **Two kinds of dependency.** *Hard*: the module cannot work without it; activation pulls
   it in. *Optional integration*: used if present through a published interface or event,
   with defined behaviour when absent. No cycles among hard dependencies.
5. **Schema is always complete.** Every installation runs every module's migrations.
   Entitlement is a run-time gate, not a schema difference. Disabling a module hides and
   blocks it; its data is retained and other modules' data is untouched.
6. **Migrations per module**: one Alembic environment, one version directory and branch
   label per module, ordered by manifest dependencies.
7. **Foreign keys** may point to platform tables and to the published tables of a *hard*
   dependency. References to an optional module are plain IDs resolved through its
   interface.
8. **Communication**: published application services (synchronous, in-process) or
   versioned domain events through a transactional outbox with idempotent consumers.
   Dashboards read published read models only.
9. **Enforcement in four places**: API dependency on every route (entitled + permitted +
   in scope), service-layer check for jobs and events, navigation and route guards in the
   frontend fed by the backend, and RLS for tenant isolation.
10. **Architecture tests in CI**: forbidden-import contracts between modules, manifest
    validation, no undeclared table access, no tenant table without RLS.
11. **Package tests**: every module's tests alone, plus integration suites for at least the
    three example packages in the brief and the full suite.

## Trade-off stated plainly
Fewer, larger modules than the 70-item list. The alternative — 70 separately migrated
modules — would split single aggregates across boundaries and make the independence rules
impossible to keep. Capabilities stay individually sellable through feature flags.

## Needs confirmation
The 38-module grouping, in particular: service master inside `materials`; RA bills inside
`service_orders`; ledger, TDS and retention inside `payables`; returns and transfers inside
`inventory`.
