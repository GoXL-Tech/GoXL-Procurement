# Database architecture — data model outline

Status: proposed outline for review; no migrations exist. Conventions per ADR-0005:
PostgreSQL, one schema, UUID primary keys, `created_at/updated_at/created_by`, money in
integer paise (`bigint`), quantities and rates `numeric(18,4)`, enumerations as checked
text. Tenant columns: `buyer_org_id` on buyer-owned rows, `vendor_org_id` on vendor-owned
rows, both on shared transaction rows; RLS on every tenant table.

## Platform (always present)

| Module | Tables | Notes |
|---|---|---|
| core.identity | `users`, `user_credentials`, `otp_challenges`, `sessions`, `password_reset_tokens` | A user belongs to exactly one organisation. Vendor users may serve several buyers through relationships, not through multiple accounts. |
| core.organisations | `organisations` (kind: buyer \| vendor \| platform), `organisation_settings` (preset, business model, rules), `business_model_profiles` (seeded), `size_presets` (seeded), `designation_labels` | Rules: min quotes, stock guard mode, match tolerance (basis points), non-L1 reason, GST hold, optional-module switches |
| core.access | `designations` (13, seeded), `permissions` (catalogue from manifests), `designation_permissions`, `user_designations`, `user_permission_overrides`, `user_scopes` (project / department / site / store) | Effective permission = designation default ± overrides |
| core.projects | `projects`, `sites`, `stores`, `departments`, `project_members` (role on project), `project_departments` (head, CAPEX share bp) | CHECK + deferred constraint: department shares = 10000 bp |
| core.entitlements | `modules` (from manifests), `capabilities`, `packages`, `package_capabilities`, `organisation_entitlements`, `licence_files` | Customer-hosted: entitlements from a signed licence |
| core.workflow | `workflow_definitions` (ladder: requisition \| award \| payment; scope: org \| project), `workflow_bands` (limit_paise, order), `workflow_band_steps` (role, order, project_scoped), `approval_requests` (subject type/id, amount, **snapshot of chain**), `approval_steps` (actor, action, comment, at) | Generic: subject is any module's record via (type, id) |
| core.audit | `audit_events` (append-only; actor, org, action, subject, before/after, request id, at) | Insert-only role; no updates or deletes |
| core.notifications | `notifications`, `notification_preferences`, `notification_deliveries` | Recipients resolved within tenant and scope |
| core.documents | `documents` (owner org, storage key, type, size, hash, scan status), `document_links` (subject type/id) | Served only via signed short-lived URLs after authorisation |
| core.ai_gateway | `ai_requests` (capability, provider, model, prompt version, input doc refs, status, cost, latency), `ai_results` (structured output, confidence, source refs), `ai_reviews` (reviewer edits, accepted values) | Provenance for every AI output |
| core (infra) | `outbox_events`, `processed_events` (idempotency), `idempotency_keys` | |

## Vendors (ADR-0004)

`vendor_profiles`, `vendor_categories`, `vendor_documents`, `vendor_bank_accounts`
(encrypted columns), `vendor_verification_history` (Layer A, platform-owned);
`buyer_vendor_relationships` (unique buyer_org_id + vendor_org_id), 
`vendor_relationship_history`, `vendor_ratings` (Layer B, buyer-owned).

## Procurement modules (outline)

| Module | Principal tables |
|---|---|
| materials | `materials` (code, HSN, UoM, category, approved brands), `material_project_rates` (tender, CAPEX, benchmark, approved qty), `services` (SAC, scope, unit), `service_project_rates` |
| budgets / tender_planning | `capex_plans`, `capex_lines`, `boq_imports`, `boq_lines`, `tender_documents`, `tender_conditions` (AI comment, suggested action, team comment, reviewed) |
| procurement_planner | `procurement_plan_items` (release-RFQ-by, lead time, need date, delay risk), `planner_nudges` |
| requisitions | `requisitions` (type: material \| service \| store_item; status; priority; amount), `requisition_lines`, `stock_guard_justifications` |
| rfq | `rfqs` (status: pending_release \| open \| closed; deadline; terms), `rfq_lines`, `rfq_invitations` (vendor_org_id, match score, reason) |
| quotations | `quotations` (sealed_at, version, round id), `quotation_lines` (rate, GST bp, freight, other, delivery days, validity, advance bp, credit days, compliance, make, deviations) |
| comparison | `comparisons`, `comparison_rows` (landed rate, rank, flags), `awards` (vendor, justification, non_l1_reason) |
| negotiation | `negotiations` (shortlist approvals), `negotiation_rounds` (type, deadline, internal_target — vendor-invisible), `round_responses` |
| purchase_orders | `purchase_orders` (version, status, ack), `po_lines`, `po_revisions`, `dispatches` |
| bulk_orders | `rate_contracts`, `site_allocations`, `call_offs` |
| service_orders | `service_orders`, `ra_bills`, `ra_bill_certifications` |
| delivery / grn | `challans` (unique po_id + challan_no), `grns`, `grn_lines` (received, rejected, inspection), `service_grns` |
| site_purchases | `site_purchases` (≤ ₹50,000 check), `site_purchase_bills` |
| inventory / assets | `stock_ledger` (append-only movements, unique source ref for exactly-once), `stock_balances` (projection), `transfers`, `returns`, `assets`, `asset_movements` |
| invoices | `invoices` (unique vendor + invoice no + FY), `invoice_lines`, `match_results` (per line, tolerance used), `match_overrides` (comment, actor) |
| gst | `gstr2b_uploads`, `gstr2b_entries`, `vendor_gst_compliance`, `invoice_gst_status` (hold flag), `gst_proofs` |
| payables | `bills`, `ledger_entries` (debit/credit, TDS, retention), `payments` (mode, bank, UTR, recorded_by), `payment_allocations` |
| bank_reconciliation | `bank_statements`, `bank_statement_lines`, `payment_matches` |

## Invariants enforced in the database
- Tenant column NOT NULL + RLS on every tenant table (CI check).
- Unique challan per PO; unique invoice per vendor per number per FY; one active
  negotiation round per negotiation (partial unique index); one relationship per
  buyer–vendor pair.
- Stock movements are append-only with a unique source reference (exactly-once from GRN).
- Audit events insert-only.
- Approval chain snapshot stored on the request; definitions can change without rewriting
  history.
