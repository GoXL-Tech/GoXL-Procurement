# ADR-0010: Module boundaries, dependencies and packaging

**Status:** Accepted (founder brief v2.0 §9): modular monolith; 38-module grouping is the
engineering baseline; capabilities separately licensable.

## Decisions
1. One deployable, one release artifact for SaaS, customer-hosted and managed.
2. 38 engineering modules (11 platform, 27 optional) own 70+ capabilities
   (`docs/product/feature-catalogue.md`). A licence is a set of **capabilities**; the
   registry resolves them to modules and their hard dependencies.
3. Machine-readable manifest per module: id, version, hard dependencies, optional
   integrations, capabilities, permissions, routes, owned tables, events, navigation
   entries, configuration schema, AI capabilities, docs path.
4. Hard dependencies are pulled in on activation; optional integrations degrade with
   defined behaviour. No cycles.
5. Every installation runs every module's migrations; entitlement is a run-time gate.
   Disabling hides and blocks a module; its data is retained.
6. One Alembic environment, one branch per module, ordered by dependencies.
7. Cross-module foreign keys only to platform tables and to published tables of hard
   dependencies; otherwise IDs resolved via public services.
8. Communication through public application services or versioned events (transactional
   outbox, idempotent consumers). Dashboards use published read models.
9. Checks on every route, job and event: entitled ∩ configured ∩ permitted ∩ in scope.
   Unentitled → 404.
10. CI architecture tests: import contracts, manifest validation, RLS coverage, no
    undeclared table access.
11. Reconciliation with the reference's "12 optional modules" (screen 3) is pending: the
    reference's module switch list is not visible. The registry supports a capability
    being *licensed* (commercial) and separately *switched on* by the organisation
    (screen 3), so both reference behaviours fit.
