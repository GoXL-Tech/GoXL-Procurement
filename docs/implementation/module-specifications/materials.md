# Module specification — `materials` (Material Master)

Owner: **Savitri** (moved from Ayush on 26 Nov 2026, ADR-0017) · Kind: optional ·
Status: **built 1 Dec 2026** — the catalogue, its endpoints, bulk upload, the quantity
ledger, purchase price history and the three published events. The module's own backend work
is complete; what remains needs other modules (see "Waiting on other modules").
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

### Still to build (needs other modules)

Nothing: orders and receipts fill the ledger and the price history, and the BOQ fills the
project lines (all 30 Dec 2026). The three events this module publishes are built (see "Published
events").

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

## Phase 3 — built (1 Dec 2026): bulk upload, quantities and prices

### Bulk upload — always two steps

| Step | Endpoint | What happens |
|---|---|---|
| 1. check | `POST /materials/imports` (`materials.manage`, multipart: `file`, `kind`, optional `project_id`) | the sheet is read and every row is checked. The reply gives the counts, the rows that passed and a line-by-line report of those that did not. **Nothing reaches the catalogue.** A copy of the file is kept through the `documents` module (purpose `material_import`, `xlsx` or `csv`, 5 MB). |
| 2. decide | `POST …/imports/{id}/confirm` or `…/cancel` (`materials.manage`) | confirm applies only the rows that passed, in one transaction; cancel throws the upload away. An upload can be decided **once**. |

Also `GET /materials/imports` (recent uploads), `GET /materials/imports/{id}` (one upload
with its error report) and `GET /materials/imports/columns` (the columns a sheet may
contain, for a template) — all `materials.view`.

Two kinds of sheet: `items` (`item_code`, `description`, `uom`, `specification`,
`category_code`, `hsn_code`, `approved_brands` separated by `;`) and `project_lines`
(`item_code`, `tender_rate_paise`, `capex_rate_paise`, `benchmark_rate_paise`,
`approved_qty`). Rates are given **in paise**, so no rupee conversion is invented. A sheet of
project rates needs a project and goes through the usual project check, so it answers **503**
while the `projects` module is not available. A sheet of rates never creates a material: an
unknown code is reported as an error.

**What the check catches (31 Dec 2026).** Everything that could not be stored is an invalid row
with its reason, so it never stops the good rows at confirmation: an item code over 40
characters (codes are compared with single spaces, as the catalogue keeps them), a rate above
9223372036854775807 paise (`bigint`), a quantity of 10^14 or more (`numeric(18, 4)`), and `NaN` or
`Infinity`. The same limits answer 422 when a line is set by hand. The row number is the one
Excel shows, blank rows included; a CSV cell with a line break is still one row. A file over 5 MB
and a damaged file are refused with 422. An upload being decided is locked, so two people
cannot both decide it.

Reading the sheet is deterministic and needs no new dependency: CSV, or the first worksheet
of an `.xlsx` file read with the standard library (`sheets.py`). The file type is decided by
what the file is, not by its name. A workbook carrying XML document-type or entity
declarations is refused before parsing, and each part is size-checked when unpacked, so a
hostile file cannot attack the reader.

### Quantity ledger

`material_quantity_ledger` is append-only, one row per source event. `GET
/materials/projects/{project_id}/items/{item_id}/quantities` (`materials.view` + project
access) gives the totals and the movements behind them:

| Field | Meaning |
|---|---|
| `ordered`, `received`, `cancelled` | the plain totals |
| `net_ordered` | ordered less cancelled |
| `awaiting_delivery` | net ordered less received |

**No remaining-budget or approved-scope figure is worked out anywhere** — which rate those
use is still open (BRG-M6), and there is a test that no such field appears.

**Who fills the ledger.** Purchase Orders records `ordered` (and the rate, for the price
history) when an order is issued and `cancelled` when it is cancelled; Receive Material
records `received`. Each uses `materials.public.record_quantity(...)`, which stores at most one row per `source_event_id`,
so the same event reported twice changes nothing.

**Orders issued before 30 Dec 2026** were never reported and are not looked up or back-filled.
Cancelling one now is not counted either (`record_quantity` answers False): it would leave
less than nothing ordered, and the project could then buy more than was approved. Their
quantity does not use up the approved quantity, and a receipt against one still counts as
received, so `awaiting_delivery` can be below zero.

### Purchase price history

`material_price_history` is append-only, one row per source event, and only prices from
orders raised inside the suite are ever stored (BRG-M7 — no legacy import).
`GET /materials/items/{item_id}/prices` needs **both** `materials.view` and the separate
`materials.price_history` licence, which is **off unless a company buys it**; a company with
only the catalogue licence gets 404. It returns the purchases newest first with the last,
lowest, highest and average rate in paise. The door for the orders module is
`materials.public.record_price(...)`, idempotent in the same way.

The price of a **cancelled** order stays stored but is left out of the list and of every
figure (31 Dec 2026). It is found by the event ids Purchase Orders sends for one order line:
`po:<id>:<line>:ordered`, `:price` and `:cancelled`.

### Public reads for other modules

`get_item`, `project_items`, `quantities`, `price_history` — all read-only, own company only,
under the caller's row-level security. Nothing is wired to another module.

### Data added by migration `mat_0002`

| Table | Holds | Rights |
|---|---|---|
| `material_imports` | one record per upload: kind, project, stored file, counts, the error report and the rows that passed (cleared once decided) | `SELECT`, `INSERT`, `UPDATE` |
| `material_quantity_ledger` | one movement per source event, with a unique key on (company, event) | `SELECT`, `INSERT` only |
| `material_price_history` | one purchase price per source event, same unique key | `SELECT`, `INSERT` only |

Forced RLS on `org_id` on all three. A ledger row names its project line **with** the
company, and a price row names its material the same way, so neither can point at another
company's row. `material_project_lines` gained a unique key on (org_id, id) for that.

### Tests

`backend/tests/test_material_events.py` — 16 tests: each event's payload, an imported
material and imported rates publishing their own events, a cancelled import publishing
nothing, no event when a record is unchanged (same values, same status, same rates), a
rolled-back transaction and a refused change leaving no event, every event belonging to the
company that caused it, row-level security on the outbox, and the manifest declaring all
three.

`backend/tests/test_material_imports.py` — 28 tests: a good CSV checked but not applied, an
Excel sheet read, every bad row reported with its line number, missing columns, unreadable
and hostile files refused, the column template, confirm applying only the rows that passed,
cancel applying nothing, an upload decided only once, uploads listed and read back, project
rates refused with 503 and then imported once the project can be checked, permission and
licence checks, the history-log entries, company isolation for uploads, an empty ledger
before any module reports anything, movements added up, the same event counted once, bad
movements refused, quantities needing the project check, a material not on the project, the
price history needing its own licence, prices recorded and read back with the same order not
counted twice, bad prices refused, company isolation for prices, no remaining-budget field
anywhere, and the public reads.

`backend/tests/test_material_import_checks.py` — 25 tests: the limits above at and just past the
edge, row numbers in CSV and Excel, damaged and oversized files, two decisions at the same
moment, and rates staying whole paise with a blank cell clearing the stored value.

## Published events (1 Dec 2026)

Three versioned events, written to the core transactional outbox (`app.core.events.publish`,
ADR-0010) **in the same transaction as the change that caused them**. So an event exists only
if the change was committed, and a change that was rolled back or refused leaves none.

| Event | When | Payload |
|---|---|---|
| `materials.item_created` v1 | a material is added, by hand **or** by a confirmed bulk import | `org_id`, `item_id`, `item_code`, `description`, `uom`, `category_id`, `hsn_code`, `status`, `source` (`manual` / `import`), `source_ref` (the upload id when imported) |
| `materials.item_updated` v1 | a material is edited, activated or deactivated | `org_id`, `item_id`, `item_code`, `status`, `reason` (`edited` / `activated` / `deactivated`), `changed` as `{field: {before, after}}` |
| `materials.project_line_changed` v1 | a material's rates or approved quantity on a project are set or changed | `org_id`, `line_id`, `project_id`, `item_id`, `item_code`, `source`, `added` (true the first time), `changed` as `{field: {before, after}}` |

Rules kept:

* **Nothing is published for an unchanged record.** Sending the same description, the same
  status or the same rates again changes nothing and publishes nothing.
* **Nothing is published for work that was not saved.** A refused row, a cancelled import or
  a rolled-back transaction leaves no event.
* A confirmed bulk import publishes **one event per material or line**, each carrying the
  upload id, while the history log keeps one entry for the whole sheet.
* The event name carries no version suffix; the outbox row holds `event_version = 1`, as in
  the other modules.

**No consumer and no relay.** Nothing listens to these events yet and nothing delivers them;
that relay is a separate work package. A consumer must be idempotent, keyed by the outbox id.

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
4. Consume `capex.boq_confirmed.v1`: **built 30 Dec**, see "The project's BOQ" below.
5. Ordered / received quantities and price history: **built 30 Dec**, by direct calls in the
   order's and the receipt's own transaction, not by events. `approved_left(db, line_id)` is
   what may still be ordered.
6. Public read for other modules: `get_item`, `list_project_lines`, `available_quantity`.

### The project's BOQ (30 Dec 2026)

`boq.py` consumes `capex.boq_confirmed.v1`, published when a project is created from its BOQ:

- a line whose item code is **exactly** that of an active material in the same unit fills the
  project line by itself: quantity, tender rate, and CAPEX rate (tender rate less the plan's
  target saving), with `source = boq`;
- every other line waits in `material_boq_proposals` with the reason. A person accepts it as an
  existing material, accepts it as a new one with a code they type, or dismisses it.
- Lines with one code are added together and their rates averaged by quantity. Figures already
  on the project are never overwritten. The same event twice changes nothing.

`GET /materials/boq-proposals?project_id=` (`materials.view`),
`POST …/{id}/accept` `{item_id | new_code}` and `POST …/{id}/dismiss` (`materials.manage`).
No code is ever generated (BRG-M1) and no name is matched by guessing (BRG-M2).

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

## Opening quantities (2 Jan 2027)

`PUT /materials/projects/{project_id}/items/{item_id}/opening` (`materials.manage`): the
quantity a project had ordered of a material before this system was used, and its value ex-GST
(`mat_0004`, table `material_openings`, one row per project line, audited). It counts as
ordered against the approved quantity, never as waiting for delivery. There is no screen for
it yet: the demonstration sets it.
