# Module specification — `materials` (Material Master)

Owner: **Savitri** (moved from Ayush on 26 Nov 2026, ADR-0017) · Kind: optional ·
Status: **Phases 1–2 built 1 Dec 2026** (the catalogue tables, the service layer and the
endpoints for materials, categories and project rates); bulk upload, the quantity ledger and
price history are still for review.
Source: founder journey PDF screen 10 (pp. 19–20), screenshot `10-material-master.jpg`.

## Purpose
The controlled item list behind requisitions, RFQs and purchase orders: what a material is,
how it is measured, which rates apply on each project, and how much is approved, ordered
and pending.

## Phase 1 — built (1 Dec 2026): the catalogue tables

The data layer only. There are **no endpoints yet**, nothing reads or writes another
module, and no bulk upload.

| Built | Notes |
|---|---|
| `material_categories` | id, org_id, code, name, `source` (`reference` / `organisation`), created_at / by. One code per company. **Nothing is seeded** — who owns the shared taxonomy is still open (BRG-O2). |
| `material_items` | id, org_id, item_code, description, specification, category_id, uom, hsn_code, approved_brands, status (`active` / `inactive`), created and updated by / at. One item code per company. |
| `material_project_lines` | id, org_id, project_id, item_id, tender / CAPEX / benchmark rate in paise, `benchmark_source`, approved_qty `numeric(18,4)`, `source` (`manual` / `boq` / `import`), source_ref, created and updated by / at. One line per material per project. |
| Module manifest | optional module, one capability `materials.catalogue` (on by default). **No permission is declared yet** — see below. |
| Migration `mat_0001` | branch label `materials`; checked up, down and up again on a real database. |
| Security | forced RLS on `org_id` on all three tables; the application role may `SELECT`, `INSERT` and `UPDATE` but **never `DELETE`** (an item in use is switched off, not removed). A category or an item is referenced **together with `org_id`**, so a row cannot point at another company's row even if the policies were bypassed. |
| Tests | `backend/tests/test_materials.py` — 34 tests (see below). |

### Open business rules, left open on purpose

| Gap | What Phase 1 does |
|---|---|
| BRG-M1 (item-code scheme) | the code is supplied; nothing generates one |
| BRG-M4 (HSN check) | digits only, which is the agreed part; the column holds up to 8 digits and the exact agreed length is still to be confirmed |
| BRG-M5 (approved brands) | a free list of names |
| BRG-M6 (remaining budget formula) | not stored and not derived anywhere |
| BRG-M8 (benchmark rate source) | only `manual` is accepted, enforced by a check constraint |
| BRG-O2 (shared taxonomy) | the table has a `source` column for a reference list, but no reference rows are created |

### The permission question of Phase 1, settled

Phase 1 declared no permission because this specification says "Super Admin receives nothing
automatically here" while the platform grants a Super Admin everything. **ADR-0016, rule 5**
is the newer decision and wins: a Super Admin holds every company-level permission of an
installed module by default. Both permissions are declared in Phase 2.

### `project_id` has no foreign key

The `projects` module is not built, and this phase does no cross-module work, so
`project_id` is stored as a plain id. It is checked once that module publishes a lookup.

### Tests

`backend/tests/test_materials.py` — 34 tests: the module is registered as a licensable
module with its one default capability and no permissions; forced RLS on all three tables;
nothing can be deleted; one company cannot see or write another's catalogue; an item cannot
use another company's category and a line cannot use another company's item; one category
code and one item code per company, with the same code allowed in a different company; an
item keeps every field the screen shows; an item may have no category; an item can be
switched off; blank code, description or unit refused; unknown status, category source or
line source refused; HSN digits accepted and letters refused; rates and quantity kept per
project; one line per material per project; decimals kept; negative rates and quantities
refused; the benchmark source is always `manual`; and rates may be left empty.

### Still to build (after Phase 2)

Excel / CSV bulk upload through `documents`, `material_quantity_ledger`,
`material_price_history`, `material_imports`, the published events, the public read interface
for other modules, and consuming the BOQ, purchase-order and goods-receipt events.

## Capabilities
| Capability | Default for module | Description |
|---|---|---|
| `materials.catalogue` | yes | Catalogue items, categories, project rates and quantities, Excel bulk upload |
| `materials.price_history` | no | Historical purchase prices per item (needs purchase order events) |

## Phase 2 — built (1 Dec 2026): managing materials and their project rates

The service layer and the endpoints. No bulk upload, no quantity ledger, no price history,
and no cross-module work.

### Endpoints

| Endpoint | Needs | What it does |
|---|---|---|
| `GET /materials/categories` | `materials.view` | the company's categories, by code |
| `POST /materials/categories` | `materials.manage` | add a category of the company's own |
| `PATCH /materials/categories/{id}` | `materials.manage` | rename it; the code never changes |
| `GET /materials/items` | `materials.view` | the catalogue, with `search`, `category_id`, `status`, `limit`, `after_code`, and `total` for the count on the screen |
| `GET /materials/items/{id}` | `materials.view` | one material |
| `POST /materials/items` | `materials.manage` | add a material (the code is supplied — BRG-M1) |
| `PATCH /materials/items/{id}` | `materials.manage` | change it; the item code is not editable |
| `POST /materials/items/{id}/deactivate` and `/activate` | `materials.manage` | switch it off or back on; there is **no delete** |
| `GET /materials/projects/{project_id}/items` | `materials.view` + project access | the materials on one project, with their rates and approved quantity |
| `PUT /materials/projects/{project_id}/items/{item_id}` | `materials.manage` + project access | assign a material to a project, or change what it has there; sending it again updates the same line |

`search` matches the item code, the description or the specification, whatever the letter
case. Every change writes to the history log: `materials.category_created`,
`materials.category_updated`, `materials.item_created`, `materials.item_updated`,
`materials.item_status_changed`, `materials.project_line_set`.

### Permissions

`materials.view` and `materials.manage` are now declared. A Super Admin holds every
company-level permission of an installed module by default (**ADR-0016, rule 5**), which
settles the question Phase 1 left open; anybody else is given them explicitly. Every route
also needs the company's `materials.catalogue` licence, and an unlicensed company gets 404 so
the module's existence is not disclosed.

### How a project reference is checked

The `projects` module does not exist, so this module **neither invents a lookup nor stores an
unchecked project id**. It offers a port instead (`materials.public`):

```
register_project_directory(check)      # check(db, org_id, project_id) -> bool
project_directory_available()
```

* No directory registered → every project endpoint answers **503** and says why. Nothing is
  written.
* Registered but the project is unknown → **422 "unknown project"**.
* Known, but the person has no access (`access.public.in_scope`, project scope) → **403**. A
  Super Admin covers the whole company.

When the projects module is built it registers one function at start-up; nothing here
changes. **Dependency to raise with its owner:** a public `project_exists(db, org_id,
project_id)` (or equivalent) for that registration, plus a project name lookup for the
screen later.

### Validation (no open rule decided here)

Item code always supplied (BRG-M1); HSN digits only (BRG-M4); approved brands a free list of
at most 20 names (BRG-M5); no remaining-budget figure (BRG-M6); `benchmark_source` always
`manual` and not settable by a caller (BRG-M8); no reference categories seeded (BRG-O2).
Rates are whole paise and never negative; the approved quantity allows at most four decimal
places and is never negative; blank code, description or unit refused; unknown fields
refused.

### Tests

`backend/tests/test_material_catalogue.py` — 30 tests: the licence check (404 unlicensed),
the Super Admin holding both permissions, a member without permission refused, 401 unsigned,
a vendor user shut out, categories added / listed / renamed and their codes unique, a
material added and read back, item codes unique per company, no code generated, bad values
refused, editing without changing the code, switching off and back on, no delete route,
search / filter / count, paging, unknown material 404, project work refused with 503 while
the projects module is missing (and nothing written), a material assigned with its rates,
different rates per project, a second assignment updating one line, unknown project refused,
a person without project access refused and then allowed once the project is in scope, bad
line values refused, another company's material refused, company isolation, and every change
appearing in the history log.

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
