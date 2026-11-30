# API and event contracts — Ayush's modules and cross-owner

> The "Workstream A / B" wording below predates the three-person screen split of
> 26 Nov 2026 (ADR-0017). Read "Workstream A" as Ayush's modules and "Workstream B" as
> Aarya's, with the exception that `materials` and `services` are now Savitri's.

Status: proposed for review (22 Nov 2026). Conventions from `outline.md` apply: `/api/v1`,
tenant from the session only, unlicensed capability → 404, missing permission → 403,
RFC 9457 errors, Idempotency-Key on create / upload / submit, money as integer paise.

## 1. Event envelope (all modules)
Written to `outbox_events` in the producer's transaction.

| Field | Meaning |
|---|---|
| `event_type` | `<module>.<name>` |
| `event_version` | integer; breaking change = new version, old one published until consumers move |
| `org_id` | tenant (buyer); vendor-side events also carry `vendor_org_id` in payload |
| `payload` | documented below; ids, codes, quantities, paise — never full documents |
| outbox `id` | idempotency key for consumers (`processed_events`) |

Consumers are idempotent and re-check the capability for the organisation before acting.
The outbox relay is still to be built (foundation item, see PR sequence).

## 2. Workstream A HTTP APIs

### projects (platform)
| Method & path | Permission | Purpose |
|---|---|---|
| GET `/projects` | `projects.view` (+ scope) | list projects the caller may see |
| GET `/projects/{id}` | `projects.view` (+ scope) | project, departments, members |
| PATCH `/projects/{id}` | `projects.manage` | name, client, dates (fields per BRG-P1) |
| PUT `/projects/{id}/members` | `projects.manage` | assign PM / Engineer-in-charge (grants project scope via `access`) |
Creation happens only through the capex wizard or `projects.public.create_project`.

### capex (project setup wizard)
| Method & path | Permission |
|---|---|
| POST `/project-setup/drafts`; GET / PATCH `/project-setup/drafts/{id}` | `capex.setup` |
| POST `/project-setup/drafts/{id}/workbook` | `capex.setup` |
| GET `/project-setup/demo-projects`, POST `/project-setup/drafts/{id}/demo/{code}` | `capex.setup`, demo organisations only (BRG-P5) |
| POST `/project-setup/drafts/{id}/documents` (tender, other) | `capex.setup` |
| POST `/project-setup/drafts/{id}/boq` (csv/xlsx), POST `…/boq/paste` | `capex.setup` |
| GET `/project-setup/templates/boq.csv`, GET `/project-setup/samples/{model}/boq` | `capex.setup` |
| POST `/project-setup/drafts/{id}/tender-extractions`; GET `/tender-extractions/{id}`; POST `/tender-extractions/{id}/review` | `capex.tender_review` + capability `capex.tender_extraction` |
| GET / POST / PATCH / DELETE `/project-setup/drafts/{id}/boq/lines[/{n}]` | `capex.setup` |
| PUT `/project-setup/drafts/{id}/capex` | `capex.setup` |
| PUT `/project-setup/drafts/{id}/departments`, PUT `…/team`, GET `/project-setup/candidates?role=` | `capex.setup` |
| POST `/project-setup/drafts/{id}/create` | `capex.setup` + `projects.create` |
| GET `/projects/{id}/boq`, `/projects/{id}/capex`, `/projects/{id}/calendar` | `capex.view` (+ scope) |

### materials / services
| Method & path | Permission |
|---|---|
| GET / POST `/materials/items`, GET / PATCH `/materials/items/{id}` | `materials.view` / `materials.manage` |
| GET / PUT `/materials/projects/{project_id}/lines[/{item_id}]` | same + project scope |
| POST `/materials/imports` | `materials.manage` |
| GET `/materials/items/{id}/price-history` | `materials.view` + capability `materials.price_history` |
| `/services/...` — same shape | `services.view` / `services.manage` |

### documents (platform)
| Method & path | Who |
|---|---|
| GET `/documents/download/{token}` | holder of a valid signed link (issued by the owning module after its own check) |
No upload endpoint of its own: uploads arrive through the owning module's endpoint, which
calls `documents.public.store`.

## 3. Platform public interfaces (Python) — consumable by both workstreams
- `documents.public`: `store`, `get`, `read_bytes`, `download_link`, `soft_delete`
  (see module-specifications/documents.md).
- `ai_gateway.public`: `submit`, `result` (ai-gateway.md).
- `projects.public`: `get_project(db, id)`, `list_projects_for(principal)`,
  `project_departments(db, id)`, `project_members(db, id)`, `create_project(...)`
  (capex only).
- `materials.public` / `services.public`: `get_item`, `list_project_lines`,
  `available_quantity`.

## 4. Events published by Workstream A
| Event | Payload (summary) | Expected consumers |
|---|---|---|
| `projects.created.v1` | project_id, code, name, business_model, start_date, duration_months | requisitions, analytics, planner |
| `projects.members_changed.v1` | project_id, added/removed (user_id, role) | notifications |
| `capex.plan_created.v1` | project_id, tender_value_paise, target_saving_bp, capex_budget_paise, allocations[{department_code, share_bp, amount_paise}] | analytics |
| `capex.boq_confirmed.v1` | project_id, lines[{line_ref, item_code?, description, line_type, uom, category_code?, quantity, tender_rate_paise, capex_rate_paise?, department_code?}] | materials, services |
| `materials.item_created.v1` / `.item_updated.v1` / `.project_line_changed.v1` | item ids, codes, project line quantities | requisitions, rfq |
| `purchase_orders.po_issued.v1` | po_id, version, vendor_org_id, project_id, lines[{line_ref, item_ref, qty, unit_rate_paise, gst_bp}] | materials, vendor_portal, grn, invoices |
| `purchase_orders.po_revised.v1` / `.po_cancelled.v1` | po_id, version, changed lines | same |

## 5. Cross-workstream contracts (Ayush ↔ Aarya) — to be agreed with Aarya
| # | Direction | Contract | Notes |
|---|---|---|---|
| X1 | rfq → vendors | `vendors.public.eligible_vendors(db, buyer_org_id, category_codes) -> list[VendorRef]` and `is_eligible(db, buyer_org_id, vendor_org_id) -> bool` (Layer A ∧ Layer B approved, not suspended) | Re-checked at invite, quote, award, PO issue (ADR-0004) |
| X2 | vendor_portal → quotations | `quotations.public.submit_quotation(db, vendor_principal, rfq_id, lines, terms, idempotency_key)`; sealed after submit; `submit_revised_rate` only in an open negotiation round | Portal owns the vendor UI; quotations owns the data |
| X3 | purchase_orders → vendor_portal | event `purchase_orders.po_issued.v1`; vendor reads via `purchase_orders.public.vendor_view(db, vendor_principal, po_id)` | vendor sees only its own POs |
| X4 | vendor_portal → purchase_orders | `purchase_orders.public.acknowledge(db, vendor_principal, po_id, version)` and `record_dispatch(...)` | emits `purchase_orders.po_acknowledged.v1` |
| X5 | purchase_orders → grn / invoices | event `po_issued` / `po_revised`; read `purchase_orders.public.po_lines(db, po_id)` | GRN and 3-way match need PO lines and rates |
| X6 | grn → materials | event `grn.receipt_recorded.v1` (po_line_ref, accepted_qty, rejected_qty) | materials ordered/received read model |
| X7 | shared taxonomy | material / service category codes used by vendors for vendor categories and RFQ matching | owner and mechanism: BRG-O2 |
| X8 | documents / ai_gateway | public interfaces above | Aarya consumes, does not modify |
