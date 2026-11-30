# Module specification — `materials` (Material Master)

Owner: **Savitri** (moved from Ayush on 26 Nov 2026, ADR-0017) · Kind: optional · Status: specification for review (no code).
Source: founder journey PDF screen 10 (pp. 19–20), screenshot `10-material-master.jpg`.

## Purpose
The controlled item list behind requisitions, RFQs and purchase orders: what a material is,
how it is measured, which rates apply on each project, and how much is approved, ordered
and pending.

## Capabilities
| Capability | Default for module | Description |
|---|---|---|
| `materials.catalogue` | yes | Catalogue items, categories, project rates and quantities, Excel bulk upload |
| `materials.price_history` | no | Historical purchase prices per item (needs purchase order events) |

## What the reference shows (screen 10)
- Table: item code, HSN, description/specification, UoM, tender rate, CAPEX rate, benchmark
  rate, last purchase, approved quantity, ordered, pending, remaining budget.
- Add item: code, description, category, UoM, HSN, tender and CAPEX rates, approved
  quantity, benchmark rate, approved brands. Bulk upload from Excel.
- Each item shows historical purchase prices and a "Raise requisition" button.
- Search, category filter, item count.

## Model — two levels
Catalogue items belong to the organisation; rates and quantities belong to a project
(the same steel section has different tender rates on two projects).

| Table | Key columns | Notes |
|---|---|---|
| `material_categories` | id, org_id, code, name, source (`reference`/`organisation`) | Reference taxonomy seeded from the founder's category list (BRG-O2) |
| `material_items` | id, org_id, item_code, description, specification, category_id, uom, hsn_code, approved_brands text[], status (`active`/`inactive`), created_by/at | Unique (org_id, item_code) |
| `material_project_lines` | id, org_id, project_id, item_id, tender_rate_paise, capex_rate_paise, benchmark_rate_paise, approved_qty numeric(18,4), source (`manual`/`boq`/`import`), source_ref | Unique (project_id, item_id) |
| `material_quantity_ledger` | id, org_id, project_line_id, kind (`ordered`/`received`/`cancelled`), qty, source_event_id (unique) | Read model filled from purchase order and GRN events, exactly once per event |
| `material_price_history` | id, org_id, item_id, project_id, unit_rate_paise, po_ref, recorded_at | From PO events; legacy import BRG-M7 |
| `material_imports` | id, org_id, document_id, rows accepted/rejected, error report | Bulk upload record |

Derived (not stored): ordered and pending quantity from the ledger, remaining budget =
(approved qty − ordered qty) × CAPEX rate *(formula to confirm — BRG-M6)*.

All tables: `org_id`, forced RLS, audit on every change.

## Behaviour
1. Add / edit / deactivate an item (`materials.manage`). Items referenced by requisitions,
   RFQs or POs cannot be deleted, only deactivated.
2. Set project rates and approved quantity for a project (`materials.manage` + project scope).
3. Bulk upload (Excel / CSV) through `documents`; parsing is deterministic; row-level
   errors returned; nothing partially applied unless the user confirms the valid rows.
4. Consume `capex.boq_confirmed.v1`: create or link catalogue items and project lines for
   BOQ lines classified as material. Matching rule (by item code? description?) is BRG-M2.
5. Consume `purchase_orders.po_issued.v1` / `po_revised.v1` / `po_cancelled.v1` and
   `grn.receipt_recorded.v1` to maintain ordered / received quantities and price history.
6. Public read for other modules: `get_item`, `list_project_lines`, `available_quantity`.

## Item code and classification
**Not implemented until decided (BRG-M1, BRG-M3).** The reference shows codes like
`STL-001`, `CEM-001` (category prefix + sequence) for materials and `SM-EPC-001` for
services, but no rule. Options recorded in the register; the module will accept a
supplied code and refuse to generate one until the rule is confirmed.

## Permissions (deny by default)
| Permission | Documented default | Source |
|---|---|---|
| `materials.view` | none documented | gap register |
| `materials.manage` | none documented (screen 10 says "Procurement and engineering" but no role mapping) | gap register |
Super Admin receives nothing automatically here; the founder's screen gives the audience
but not the permission split. Recorded as gaps; Super Admin can grant explicitly.

## Events
Published: `materials.item_created.v1`, `materials.item_updated.v1`,
`materials.project_line_changed.v1`.
Consumed: `capex.boq_confirmed.v1`, `purchase_orders.po_issued.v1`, `…po_revised.v1`,
`…po_cancelled.v1`, `grn.receipt_recorded.v1` (Aarya).

## Tests required
Tenant isolation; unlicensed → 404; permission denials; unique codes; project scope;
import error reporting; idempotent event consumption (same event twice → counted once);
deactivation instead of deletion when referenced; boundary checks.

## Open items
BRG-M1 … BRG-M8, BRG-O2 (business-rule register).
