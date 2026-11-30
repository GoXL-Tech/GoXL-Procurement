# Module specification — `services` (Service Master)

Owner: **Savitri** (moved from Ayush on 26 Nov 2026, ADR-0017) · Kind: optional · Status: specification for review (no code).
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
