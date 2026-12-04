# Module specification — `services` (Service Master)

Owner: **Savitri** (moved from Ayush on 26 Nov 2026, ADR-0017) · Kind: optional ·
Status: **Phase 1 built 2 Dec 2026** (the three catalogue tables and the management
endpoints); the rest of this specification is still for review.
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
refused. No consumer and no relay yet.

### How a project reference is checked

The `projects` module does not exist, so this module **neither invents a lookup nor stores
an unchecked project id**. It offers a port (`services.public`):

```
register_project_directory(check)      # check(db, org_id, project_id) -> bool
project_directory_available()
```

No directory registered → every project endpoint answers **503** and nothing is written.
Registered but unknown → **422**. Known but the person has no project access → **403**
(a Super Admin covers the whole company).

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

### Remaining phases

| Phase | Contents |
|---|---|
| 2 | Bulk import of services through `documents` (`service_imports`), the same two-step check-then-confirm as materials |
| 3 | `service_quantity_ledger` for awarded and cancelled quantities, and the balance to award, once the Service Orders module publishes award events (BRG-O1, Aarya) |
| 4 | Consuming `capex.boq_confirmed.v1` for lines classified as service (needs CAPEX and BRG-M3) |

## Model
| Table | Key columns |
|---|---|
| `service_categories` | id, org_id, code, name, source |
| `service_items` | id, org_id, service_code, title, scope_of_work, category_id, unit, sac_code, status |
| `service_project_lines` | id, org_id, project_id, item_id, tender_rate_paise, capex_rate_paise, approved_qty, source, source_ref |
| `service_quantity_ledger` | id, org_id, project_line_id, kind (`awarded`/`cancelled`), qty, source_event_id (unique) |
| `service_imports` | id, org_id, document_id, rows accepted/rejected, error report |

Derived: awarded and balance quantity; approved scope value = Σ approved qty × CAPEX rate
*(to confirm — BRG-M6)*.

## Behaviour
Same pattern as `materials`: manage items and project lines, import through `documents`,
consume `capex.boq_confirmed.v1` for lines classified as service, consume award events
(service orders module, Aarya — BRG-O1) for awarded quantities, publish item and
project-line events. Separate module so a customer can license services without materials
and vice versa.

## Permissions
`services.view`, `services.manage` — no documented defaults; gap register.

## Open items
BRG-M1 (code scheme), BRG-M3 (classification), BRG-M4 (SAC validation), BRG-M6, BRG-O1.
