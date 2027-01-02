# Module specification — `services` (Service Master)

Owner: **Savitri** (moved from Ayush on 26 Nov 2026, ADR-0017) · Kind: optional ·
Status: **Phase 2 built 4 Dec 2026** (bulk import and the awarded-quantity ledger, on top
of Phase 1's catalogue tables and management endpoints); the rest of this specification is
still for review.
Source: founder journey PDF screen 10 (p. 20), screenshot `10b-service-master.jpg`.

## Purpose
The controlled list of services and works (scope of work, SAC, unit, rates) behind service
requisitions, RFQs for services and service orders.

## Capabilities
| Capability | Default | Description |
|---|---|---|
| `services.catalogue` | yes | Service catalogue, categories, project rates and quantities, import |

## What the reference shows
- Counts: services in master, approved scope value, balance to award, categories.
- Table: service code, SAC, scope of work, unit, tender rate, CAPEX rate, approved,
  awarded, balance, source (e.g. "Tender / BOQ").
- "Fetched automatically from the tender / BOQ during project setup"; add or import more.
- Service categories seen in the vendor form: Civil & Structural Works, Erection &
  Fabrication, Electrical Works, Piping & Mechanical Works, Painting & Insulation,
  Scaffolding & Shuttering, Equipment Hire, Transport & Logistics, Inspection & Testing,
  Maintenance / AMC, Manpower Supply, Consultancy.

## Phase 1 — built (2 Dec 2026): catalogue and management endpoints

A separate, licensable module: a customer may license services without materials, so this
module never depends on `materials` and keeps its own project directory port.

### Data — migration `svc_0001` (branch label `services`)

| Table | Holds | One per |
|---|---|---|
| `service_categories` | code, name, `source` (`reference` / `organisation`) | one code per company |
| `service_items` | service code, title, scope of work, category, unit, SAC code, `active` / `inactive`, created and updated by / at | one service code per company |
| `service_project_lines` | tender rate and CAPEX rate in paise, approved quantity `numeric(18,4)`, `source` (`manual` / `boq` / `import`), source reference | one line per service per project |

A service is **not** a product: there is no HSN code, no brand list, no specification field
and no stock here. A service line carries **no benchmark rate** — that belongs to materials.

Forced RLS on `org_id` on all three tables; the application role may `SELECT`, `INSERT` and
`UPDATE` but **never `DELETE`** (a service in use is switched off). A child row references
`(org_id, id)`, so it cannot point at another company's row even if the policies were
bypassed. Checked up, down and up again on a real database.

### Endpoints

| Endpoint | Needs | What it does |
|---|---|---|
| `GET /services/categories` | `services.view` | the company's categories, by code |
| `POST /services/categories` | `services.manage` | add a category of the company's own |
| `PATCH /services/categories/{id}` | `services.manage` | rename it; the code never changes |
| `GET /services/items` | `services.view` | the catalogue — `search` (code, title or scope of work), `category_id`, `status`, `limit`, `after_code`, plus `total` |
| `GET /services/items/{id}` | `services.view` | one service |
| `POST /services/items` | `services.manage` | add a service (the code is supplied — BRG-M1) |
| `PATCH /services/items/{id}` | `services.manage` | edit it; the service code is not editable |
| `POST /services/items/{id}/deactivate` · `/activate` | `services.manage` | switch off / on — there is **no delete route** |
| `GET /services/projects/{project_id}/items` | `services.view` + project access | the services on one project with their rates |
| `PUT /services/projects/{project_id}/items/{item_id}` | `services.manage` + project access | put a service on a project or change what it has there |

### Security

Every route needs the company's `services.catalogue` licence; an unlicensed company gets
**404**, so the module's existence is not disclosed. `services.view` and `services.manage`
are declared, and a Super Admin holds both by default (**ADR-0016, rule 5**). Vendor
organisations get 404. Every change is written to the history log
(`services.category_created`, `…category_updated`, `…item_created`, `…item_updated`,
`…item_status_changed`, `…project_line_set`).

### Published events

`services.item_created`, `services.item_updated` and `services.project_line_changed`,
version 1, written to the core transactional outbox **in the same transaction** as the
change. Nothing is published for an unchanged record or for work that was rolled back or
refused. The shared event relay now exists; this phase itself did not install a consumer
for these Service Master events.

### How a project reference is checked

The `projects` module **now exists** (Ayush). Service Master still never invents a project
lookup or stores an unchecked project id: its `services.public` directory port is
registered from `app/main.py` by `wire_project_directory` on the current `main`:

```
register_project_directory(check)      # check(db, org_id, project_id) -> bool
project_directory_available()
```

On the current application this directory is wired, so the absence-of-directory safeguard
is **not a normal blocker**. If the application is created without a directory,
project endpoints still answer **503** without writing; unknown project → **422**;
known project but no project access → **403** (Super Admin covers its own company).

### Open business rules, left open on purpose

| Gap | What Phase 1 does |
|---|---|
| BRG-M1 (code scheme) | the service code is supplied; nothing generates one |
| BRG-M3 (service or material) | nothing classifies a line automatically |
| BRG-M4 (SAC check) | digits only, the agreed part; the column holds up to 8 digits and the agreed length is still to be confirmed |
| BRG-M6 (approved scope value, balance to award) | no such figure is worked out anywhere |
| BRG-O2 (shared taxonomy) | the `source` column exists for a reference list, but no reference categories are seeded |

### Tests

`backend/tests/test_services.py` — 43 tests: the module registers as a licensable module
with its capability, permissions and events and without depending on materials; forced RLS;
no product columns on a service; nothing can be deleted; licence 404; both permissions on a
Super Admin; a member without permission refused; 401 unsigned; vendor 404; categories added,
listed, renamed and unique; a service added and read back with its scope of work, unit and
SAC; codes unique per company; no code generated; bad values refused (including an attempt to
send `hsn_code`); SAC digits accepted and letters refused; editing without changing the code;
switching off and on; no delete route; search by code, title and scope of work, filter by
category and status, count and paging; project work refused with 503 and nothing written; a
service put on a project with its rates; different rates per project; one line per service per
project; unknown project; project access refused then allowed; bad line values refused
(including `benchmark_rate_paise`, which a service line does not have); no scope-value field;
company isolation for the catalogue, for project lines, for raw SQL and for categories; the
history log; the three events; nothing published when unchanged; rollback and refusal leaving
no event; and the public reads.

## Phase 2 — built (4 Dec 2026): bulk import and the awarded-quantity ledger

### Bulk import

Two steps, always, and **nothing reaches the catalogue until a person confirms**:

1. `POST /services/imports` with a CSV or `.xlsx` file and a `kind`. Every row is checked,
   the rows that passed are kept with the import record, and every refused row is reported
   with its line number, its service code and the reason. The reply says
   `rows_total`, `rows_accepted`, `rows_rejected`. The catalogue is untouched.
2. `POST /services/imports/{id}/confirm` applies the accepted rows in one transaction, or
   `POST /services/imports/{id}/cancel` throws the import away. An import is decided once;
   a second confirm or cancel answers 422. If applying any row fails, the whole
   confirmation rolls back, nothing is applied and the import stays `checked`.

| Endpoint | Who | What |
|---|---|---|
| `GET /services/imports/columns` | `services.view` | the columns each sheet kind may contain |
| `GET /services/imports` | `services.view` | recent imports, newest first |
| `GET /services/imports/{id}` | `services.view` | one import with its counts, accepted rows and error report |
| `POST /services/imports` | `services.manage` | step 1: upload and check |
| `POST /services/imports/{id}/confirm` | `services.manage` | step 2: apply the accepted rows |
| `POST /services/imports/{id}/cancel` | `services.manage` | step 2: throw it away |

Sheet columns (nothing else is read, and nothing is invented):

| Kind | Required | Optional |
|---|---|---|
| `items` | `service_code`, `title`, `unit` | `scope_of_work`, `category_code`, `sac_code` |
| `project_lines` | `service_code` | `tender_rate_paise`, `capex_rate_paise`, `approved_qty` |

Rates are given in paise, so no rupee conversion is invented. A service code must be in the
sheet and is never generated (BRG-M1). A SAC code is only checked for digits, with no
assumed length (BRG-M4). A sheet of `project_lines` needs a project and goes through the
same project check as every other project endpoint. The `projects` module and
`wire_project_directory` now exist, so normal project imports can be checked; **503**
remains the safe fallback only when no directory is registered. Import never bypasses it.

File safety: the uploaded file is kept through the `documents` platform under the declared
`service_import` purpose (`xlsx`, `csv`, at most 5 MB). The reader is dependency-free and
deterministic: the file type is decided by its bytes and not its name, a workbook carrying
a `DOCTYPE` or `ENTITY` declaration is refused before parsing, each unpacked part is limited
to 40 MB, and a sheet may hold at most 2000 rows and 40 columns. No formula is worked out,
only the value already saved in the cell, and every value comes back as text.

**What the check catches (31 Dec 2026).** Everything that could not be stored is a refused row
with its reason, so it never stops the good rows at confirmation: a service code over 40
characters (codes are compared with single spaces, as the catalogue keeps them), a rate above
9223372036854775807 paise (`bigint`), a quantity of 10^14 or more (`numeric(18, 4)`), and `NaN` or
`Infinity`. The same limits answer 422 when a line is set by hand. The line number is the row
number Excel shows, blank rows included. A damaged file or one over 5 MB is refused with 422.
An import being decided is locked, so two people cannot both decide it.

`project_lines` replaces the whole line: an empty cell **or a missing column clears** the value
stored now. The screen does not warn about that yet.

An applied row publishes exactly the event a manual change would —
`services.item_created.v1` or `services.project_line_changed.v1` — with
`source: "import"` and `source_ref` naming the import, in the same transaction. A cancelled
or rolled-back import publishes nothing. One history entry (`services.import_checked`, then
`services.import_applied` or `services.import_cancelled`) covers the whole sheet.

### Awarded-quantity ledger

`service_quantity_ledger` records how much of a service on a project has been **awarded**
and how much of that was **cancelled**. It is a read model: it is filled only from what
another module reports, never from anything this module decides.

- Append-only. The application holds `SELECT` and `INSERT` only: no `UPDATE`, no `DELETE`.
- Idempotent by source event: `UNIQUE (org_id, source_event_id)`, so a module that reports
  the same event twice changes nothing. `record_awarded_quantity` returns `False` then.
- Written in the caller's transaction, so a quantity exists only if the award that caused
  it was saved too.
- `GET /services/projects/{project_id}/items/{item_id}/quantities` (`services.view`) gives
  the totals and the movements behind them, after the usual project check.

**Service Orders now fills awarded quantities in eligible cases.** Aarya's
`service_orders` module calls `services.public.record_awarded_quantity` when an
approved Service Order is **released**, inside that order's transaction; it also publishes
`service_orders.quantity_ordered.v1`. An award counts only when the order has a
project and its service is already a line on that project. Each released order line has
a unique source event id, so retries do not double-count. Draft or cancelled-before-release
orders do not award quantity. This is **direct public-interface integration**, not a
Service Master consumer of the published event. The ledger's `cancelled` movement kind
is supported, but reversal of released awards is not automatically implemented here.
The existing isolated tests with synthetic event ids remain useful.

### Calculations

Only what the ledger itself supports is worked out:

| Figure | How |
|---|---|
| `awarded` | Σ of the `awarded` movements |
| `cancelled` | Σ of the `cancelled` movements |
| `net_awarded` | `awarded` less `cancelled` |

**Deliberately not worked out, and not offered anywhere:** balance to award, approved scope
value and any remaining-budget figure. Each needs the approved quantity or a project rate,
and which rate applies is still open (BRG-M6). Awards from released Service Orders are
now recorded (one concrete part of BRG-O1); any broader reversal/cancellation rules
remain open. A test asserts that no balance/scope key appears in a Service Master reply,
so the calculation gap cannot be closed by accident.

### Public interface added

| Call | For |
|---|---|
| `project_line_id(db, project_id, item_id)` | find the line a movement belongs to |
| `record_awarded_quantity(...)` | Service Orders reports an award or a cancellation |
| `awarded_quantities(db, project_line_id)` | awarded, cancelled, net awarded |
| `quantity_movements(db, project_line_id)` | the movements behind those totals |

### Security

Forced row-level security on both new tables, with every policy keyed on
`org_id = app_current_org()`. The ledger's foreign key is composite
(`(org_id, project_line_id) → service_project_lines (org_id, id)`), so a movement can never
point at another company's line. Reading needs `services.view`, importing needs
`services.manage`, both need the `services.catalogue` licence (404 without it), and project
endpoints still need project access (403). A Super Admin holds both permissions by default
(ADR-0016, rule 5).

### Tests — `tests/test_service_imports.py` (31)

The two new tables and their forced row-level security; the ledger append-only for the
application; a good CSV checked but not applied; an `.xlsx` sheet read; every kind of bad
row reported with its line number; a sheet missing columns; an unreadable file; a workbook
with XML declarations refused; the published column template; confirm applying only the
accepted rows; the import publishing the same events a manual change would, with
`source: "import"`; a cancelled import publishing nothing; decided only once; a failed row
rolling the whole confirmation back; imports listed and read back; project rates refused
with 503 and then imported once the project can be checked; a bad rate reported not stored;
permission and licence; the history log; company isolation for imports; nothing awarded
until another module says so; movements added up; the same event counted once; bad movements
refused; quantities needing the project check; a service not on the project; company
isolation for movements; no balance-to-award figure offered; and the public interface.

`tests/test_service_import_checks.py` (25): the limits above at and just past the edge, row
numbers in CSV and Excel, damaged and oversized files, two decisions at the same moment, and
rates staying whole paise with a blank cell clearing the stored value.

### Dependencies (verified on `main`, 7 Dec 2026)

| What | Module built? | Connected to Service Master? | Current state |
|---|---|---|---|
| `documents` platform | **yes** | **yes** | Uploaded import sheets are stored through Documents. |
| `projects` (Ayush) | **yes** | **yes** | `app/main.py` wires `projects.public.exists` through `services.public.register_project_directory`. Project imports and reads now use the real directory, with the existing 503 safeguard if no directory is registered. |
| `service_orders` (Aarya) | **yes** | **yes, for eligible released orders** | On release, Service Orders calls `record_awarded_quantity` directly for a service already mapped to that project. It publishes `service_orders.quantity_ordered.v1` as well; no separate Service Master event consumer is required for this current path. Reversal/cancellation of awarded quantity is not yet an automatic flow. |
| `capex` (Ayush) | **yes** | **yes** (30 Dec 2026) | `boq.py` consumes `capex.boq_confirmed.v1`: a service line whose code is exactly that of an active service in the same unit fills the project line; every other one waits in `service_boq_proposals` for a person (`/services/boq-proposals`: list, accept as existing or as new with a typed code, dismiss). Service or material is what the BOQ line itself says (its Type column). |

### Remaining work

| Area | State |
|---|---|
| Released Service Order awards | **Already connected** by Aarya through the public interface, for project-mapped service lines. |
| CAPEX/BOQ Phase 3 | **Built 30 Dec 2026**, as above and as in Material Master ("The project's BOQ"). |
| Approved scope value and balance to award | **Pending founder rule** BRG-M6: which quantity/rate and how the balance is calculated. No figure should be invented. |
| Award reversals / cancellation behavior | **Pending agreed business rule** for released Service Orders (remaining BRG-O1 scope). The ledger supports `cancelled` movements, but the current Service Orders cancellation route does not reverse released awards. |

## Model
| Table | Key columns |
|---|---|
| `service_categories` | id, org_id, code, name, source |
| `service_items` | id, org_id, service_code, title, scope_of_work, category_id, unit, sac_code, status |
| `service_project_lines` | id, org_id, project_id, item_id, tender_rate_paise, capex_rate_paise, approved_qty, source, source_ref |
| `service_quantity_ledger` | id, org_id, project_line_id, kind (`awarded`/`cancelled`), qty, source_event_id (unique) |
| `service_imports` | id, org_id, document_id, rows accepted/rejected, error report |

Derived, and built: awarded, cancelled and net awarded, from the ledger alone.
Derived, and **not** built: balance to award and approved scope value
(= Σ approved qty × CAPEX rate) *(awaiting founder approval — BRG-M6, BRG-O1)*.

## Behaviour
Current behavior: manage items and project lines, import through `documents`, validate
projects through the registered `projects.public` directory, receive released Service Order
awards through the `services.public` API, and publish item/project-line events.
A project's confirmed BOQ fills its service lines (30 Dec 2026). Separate module, so a customer can license
services without materials and vice versa.

## Permissions
`services.view`, `services.manage` — Super Admin holds both by default
(ADR-0016, rule 5); defaults for other designations still follow the permission-gap register.

## Open items
BRG-M1 (code scheme), BRG-M3 (classification), BRG-M4 (SAC validation), BRG-M6
(balance/scope calculation), and the **remaining** BRG-O1 award reversal/cancellation
decisions. Released-order award recording itself is implemented.
