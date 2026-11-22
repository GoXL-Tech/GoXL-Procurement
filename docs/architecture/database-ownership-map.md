# Database ownership and migration map

Status: existing rows reflect the code on PR #5's head (`7871622`); planned rows are
proposals for review. One owner per table; only the owner's code writes it (enforced by
`tests/test_boundaries.py`). Each module has its own Alembic branch (label = module id).

## Existing (PRs #1–#5)

| Module (owner) | Branch | Revisions | Tables / SQL functions |
|---|---|---|---|
| core (Ayush) | `core` | core_0001 | outbox_events; app_current_org(), app_is_platform(), app_forbid_change() |
| organisations (Ayush) | `organisations` | org_0001–0003 | organisations, organisation_profiles, organisation_settings, rule_presets, business_model_profiles; organisation_public_info(), organisations_register() |
| audit (Ayush) | `audit` | audit_0001 | audit_events |
| entitlements (Ayush) | `entitlements` | ent_0001 | registry_modules, registry_capabilities, packages, package_capabilities, organisation_entitlements, organisation_capability_settings |
| identity (Ayush) | `identity` | idn_0001–0003 | users, user_credentials, sessions, password_reset_tokens, otp_challenges; identity_* functions |
| access (Ayush) | `access` | acc_0001–0002 | system_roles, role_default_permissions, user_roles, org_role_permissions, org_role_inheritance, user_permission_overrides, user_scopes, super_admin_recovery_cases; access_* functions |

## Planned — foundation (Ayush, coordinator)

| Module | Branch | Depends on (heads) | Tables |
|---|---|---|---|
| org chart (5b) | inside `organisations` and `access` | org_0003, acc_0002 | org_chart_entries; (invitations reuse identity tokens) |
| workflow (#6) | `workflow` | acc_0002 | workflow_definitions, workflow_bands, workflow_band_steps, approval_requests, approval_steps |

## Planned — Workstream A (Ayush)

| Module | Branch | Depends on | Tables |
|---|---|---|---|
| documents (platform) | `documents` | core | documents |
| ai_gateway (platform) | `ai_gateway` | documents | ai_requests, ai_results |
| projects (platform) | `projects` | org_0003, acc_0002 | projects, project_departments, project_members |
| materials | `materials` | projects, documents | material_categories, material_items, material_project_lines, material_quantity_ledger, material_price_history, material_imports |
| services | `services` | projects, documents | service_categories, service_items, service_project_lines, service_quantity_ledger, service_imports |
| capex | `capex` | projects, documents, ai_gateway, materials, services | capex_setup_drafts, capex_boq_imports, capex_boq_lines, capex_plans, capex_allocations, capex_procurement_calendar, capex_tender_extractions |
| requisitions | `requisitions` | materials, workflow | (later spec) |
| rfq, quotations, negotiation, purchase_orders | own branches | per dependency map | (later specs) |

## Planned — Workstream B (Aarya)
vendors (`vendors`: vendor_profiles, vendor_documents, vendor_bank_accounts,
vendor_verification_history, buyer_vendor_relationships, vendor_relationship_history,
vendor_ratings), vendor_portal, grn, invoices, gst, payables — specified by Aarya.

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
