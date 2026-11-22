# Module dependency map

Status: proposed (22 Nov 2026). Hard dependency = cannot work without (activation pulls it
in, foreign keys allowed). Optional integration = uses it through `public` services or
events if present, with defined behaviour when absent. Platform modules are always
installed, so optional modules may use their `public` interfaces freely.

## Graph

```mermaid
flowchart LR
  subgraph Platform["Platform (always installed)"]
    core --- organisations & audit & identity & access & entitlements & jobs
    orgchart["org chart (5b)"]
    workflow["workflow / approvals (#6)"]
    projects
    documents
    ai_gateway
  end
  subgraph A["Workstream A — Ayush"]
    capex
    materials
    services
    requisitions
    rfq
    quotations
    negotiation
    purchase_orders
  end
  subgraph B["Workstream B — Aarya"]
    vendors
    vendor_portal
    grn["delivery / grn"]
    invoices["invoices / gst"]
    payables["payables / ledger"]
  end

  capex -->|hard| materials
  capex -->|hard| services
  requisitions -->|hard| materials
  requisitions -.optional.-> services
  rfq -->|hard| vendors
  rfq -->|hard| materials
  rfq -.optional.-> services
  rfq -.optional.-> requisitions
  quotations -->|hard| rfq
  negotiation -->|hard| quotations
  purchase_orders -->|hard| vendors
  purchase_orders -->|hard| materials
  purchase_orders -.optional.-> quotations
  vendor_portal -->|hard| vendors
  vendor_portal -.optional.-> rfq & quotations & purchase_orders & invoices
  grn -->|hard| purchase_orders
  invoices -->|hard| purchase_orders & grn
  payables -->|hard| invoices
```

## Table form

| Module | Hard dependencies | Optional integrations | Uses platform |
|---|---|---|---|
| projects (platform) | — | — | organisations, access, identity, audit |
| documents (platform) | — | — | audit, entitlements (caller's capability), access |
| ai_gateway (platform) | — | documents | audit, jobs |
| capex | materials, services | ai_gateway (tender extraction), documents | projects, access, jobs |
| materials | — | capex (BOQ events), purchase_orders (ordered qty events), grn (received qty events) | projects, documents |
| services | — | capex (BOQ events), purchase_orders / service orders (awarded qty events) | projects, documents |
| requisitions | materials | services, inventory (stock guard, unassigned), capex (calendar) | projects, workflow, access |
| rfq | vendors, materials | services, requisitions, ai_gateway (vendor matching) | workflow, documents |
| quotations | rfq | vendor_portal (submission), ai_gateway (extraction) | documents |
| negotiation | quotations | vendor_portal | workflow |
| purchase_orders | vendors, materials | quotations (award), requisitions, services | workflow, documents |
| vendors (B) | — | — | documents, access |
| vendor_portal (B) | vendors | rfq, quotations, negotiation, purchase_orders, invoices, gst, payables | identity |

Changes from ADR-0010's original grouping (founder decision 22 Nov):
- `materials` and `services` are **separate modules** (Material Master, Service Master).
- `capex` depends on both because the setup wizard classifies BOQ lines into them.
  Each can still be licensed without `capex` (items added manually or by import).
- `projects` is a platform module (it was `core.projects` in the catalogue).
- `documents` and `ai_gateway` are platform modules built in Workstream A and consumed
  by Workstream B.

## Cross-workstream integration points (contracts in `API-contracts/workstream-contracts.md`)
1. RFQ → vendors: eligible vendors for categories (Layer A ∧ Layer B approved).
2. Vendor portal → quotations: sealed quotation submission, negotiation responses.
3. Purchase orders → vendor portal: PO issued / revised; portal → PO: acknowledgement.
4. Purchase orders → delivery/GRN, invoices: PO lines and quantities.
5. GRN → materials: received quantities (read model).
6. Category taxonomy shared by materials/services (Ayush) and vendors (Aarya) — BRG-O2.
