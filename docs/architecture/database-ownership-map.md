# Database ownership and migration map

Status: owners updated 30 Nov 2026 for the three-person screen split (ADR-0017). One owner
per table; only the owner's code writes it (enforced by `tests/test_boundaries.py`). Each
module has its own Alembic branch (label = module id). The platform modules below are a
**shared base**: anyone may change them, in small separate commits, telling the others.

## Existing (built)

| Module (owner) | Branch | Revisions | Tables / SQL functions |
|---|---|---|---|
| core (shared) | `core` | core_0001 | outbox_events; app_current_org(), app_is_platform(), app_forbid_change() |
| organisations (shared) | `organisations` | org_0001–0006 | organisations, organisation_profiles, organisation_settings, rule_presets, business_model_profiles; organisation_public_info(), organisations_register() |
| audit (shared) | `audit` | audit_0001 | audit_events |
| entitlements (shared) | `entitlements` | ent_0001 | registry_modules, registry_capabilities, packages, package_capabilities, organisation_entitlements, organisation_capability_settings |
| identity (shared) | `identity` | idn_0001–0003 | users, user_credentials, sessions, password_reset_tokens, otp_challenges; identity_* functions |
| access (shared) | `access` | acc_0001–0002 | system_roles, role_default_permissions, user_roles, org_role_permissions, org_role_inheritance, user_permission_overrides, user_scopes, super_admin_recovery_cases; access_* functions |

Also built since: `documents` (shared, built by Aarya) and Aarya's `vendors` module
(vnd_0001–0008).

Also built: `notifications` (Savitri, branch `notifications`, not_0001–0004) —
`notifications` (forced RLS on `org_id` **and** `recipient_user_id`; the application role
may update only `read_at`), `notification_rules` and `notification_rule_events` for a
company's reminder rules, and `notification_deliveries` for the delivery log (forced RLS on
`org_id`).

## Planned — shared platform

`relay` is **built** (30 Nov 2026): `relay_deliveries` (one row per event and consumer),
plus `outbox_pending()` and `outbox_mark_published()` in `core` (core_0002), because
`outbox_events` is core's table.


| Module | Owner | Branch | Depends on (heads) | Tables |
|---|---|---|---|---|
| org chart | **Ayush** | inside `organisations` and `access` | org_0003, acc_0002 | org_chart_entries; (invitations reuse identity tokens) |
| workflow (approval engine) | **Aarya** | `workflow` | acc_0002 | **built 30 Nov 2026** — see `app/platform/workflow/migrations/0001_workflow.py` |
| notifications | **Savitri** | `notifications` | core, identity | **built 1 Dec 2026** — see `app/platform/notifications/migrations/` |
| material reconciliation | **Savitri** | `reconciliation` | rcn_0001 | material_reconciliation |

## Planned — Ayush

| Module | Branch | Depends on | Tables |
|---|---|---|---|
| documents (platform) | `documents` | core | documents |
| ai_gateway (platform) | `ai_gateway` | documents | ai_requests, ai_results |
| projects (platform) | `projects` | org_0001, idn_0001, acc_0001 | **built 30 Nov 2026** — projects, project_departments, project_members |
| capex | `capex` | projects, documents | **built 4 Dec 2026** — capex_setup_drafts, capex_boq_lines, capex_plans, capex_allocations. No separate import table: a BOQ is validated whole and written in one go. ai_gateway (tender reading), materials and services (the write-back) are still open.|
| requisitions | `requisitions` | materials, workflow, projects | **built 4 Dec 2026** — `requisitions` (one table); see `module-specifications/requisitions.md` |
| rfq | `rfq` | requisitions, vendors | **built 4 Dec 2026** — rfqs, rfq_vendors |
| quotations, purchase_orders | own branches | per dependency map | (later specs) |
| analytics (Dashboard, CEO Summary) | `analytics` | reads other modules' public interfaces, through readers registered at start-up | **none** (built 9 Dec 2026; owns no tables, writes nothing) |

## Planned — Savitri

| Module | Branch | Depends on | Tables |
|---|---|---|---|
| materials | `materials` | projects, documents | material_categories, material_items, material_project_lines, material_imports, material_quantity_ledger, material_price_history **(all six built 1 Dec 2026, mat_0001–0002)** |
| services | `services` | projects, documents | service_categories, service_items, service_project_lines, service_quantity_ledger, service_imports |

`materials` and `services` moved from Ayush to Savitri on 26 Nov 2026. `capex` hard-depends
on both, so their contract has to be published before Project & CAPEX Setup can be built
(open question O-3 in the ownership register). Project members stay in Ayush's `projects`
module even though the Project Teams screen is Savitri's (O-2).

## Planned — Aarya
vendors (`vendors`: vendor_profiles, vendor_documents, vendor_bank_accounts,
vendor_verification_history, buyer_vendor_relationships, vendor_relationship_history,
vendor_ratings), vendor_portal, grn, invoices, gst, payables, service_orders,
bulk_orders, inventory (`inventory`: inventory_stores, inventory_stock_items,
inventory_stock_moves, inventory_assets, inventory_asset_events, inventory_reusable_lots,
inventory_reusable_events **built 5 Dec 2026, inv_0001**), reporting (`reporting`: reporting_import_batches,
reporting_import_removals, reporting_purchase_history **built 5 Dec 2026, rep_0001**), and the `workflow` approval engine — specified by Aarya.

## Planned — later pool (no owner yet)
negotiation, procurement_planner, market_rates, procurement_assistant.

## Rules
1. Tenant table → `org_id NOT NULL` (or `vendor_org_id` / both), `enable_rls()`, grants
   via `grant_app()`. The RLS-coverage test fails otherwise.
2. Foreign keys only to platform tables and to tables of **hard** dependencies.
   Example: `capex_boq_lines.project_id → projects.id` (platform) is allowed;
   `material_quantity_ledger` does **not** reference `purchase_orders` (optional) — it
   stores the event id.
3. Cross-module reads inside SQL functions go through the owner's published function
   (pattern: `organisation_public_info()`), never its table.
4. A revision declares `depends_on` only on heads it actually needs — not on revisions
   already implied (Alembic limitation found in PR #5).
5. Migrations are additive and reversible; no data migration across modules.
6. Unmerged migrations may be edited in place on their own branch; merged ones never.
