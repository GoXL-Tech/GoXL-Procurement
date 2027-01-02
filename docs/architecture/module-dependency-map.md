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
    orgchart["org chart — Ayush"]
    workflow["workflow / approvals — Aarya"]
    notifications["notifications — Savitri"]
    relay["relay — event delivery (built)"]
    projects
    documents
    ai_gateway
  end
  subgraph AY["Ayush"]
    capex
    requisitions
    rfq
    quotations
    purchase_orders
    analytics["analytics — dashboard, CEO summary"]
  end
  subgraph AA["Aarya"]
    vendors
    vendor_portal
    receiving["receive material — challans, GRN"]
    invoices["invoices / gst"]
    payables["payables / ledger"]
    reporting["reports, past data, forecast"]
    market_rates["market rate intelligence"]
  end
  subgraph SA["Savitri"]
    materials
    services
  end
  subgraph LP["Later pool — no owner yet"]
    negotiation
    planner["AI procurement planner"]
    assistant["AI procurement assistant"]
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
  receiving -->|hard| purchase_orders & inventory & materials & vendors
  receiving -.optional.-> service_orders & payables
  invoices -->|hard| purchase_orders & receiving & payables & vendors
  reporting -->|hard| purchase_orders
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
| receiving (B) | purchase_orders, inventory, materials, vendors | service_orders (Service GRN), payables (site purchase bills) — through ports joined in `app/main.py`; publishes `receiving.grn_recorded` and `receiving.service_grn_recorded` | projects, documents, audit |
| invoices (B) | purchase_orders, receiving, payables, vendors | — ; offers its invoices to Bills & Payables and GST Verification through payables' registries; listens to `workflow.approval_decided`; publishes `invoices.invoice_submitted`, `invoices.mismatch_found`, `invoices.invoice_verified`, `invoices.invoice_paid` | workflow, organisations (match tolerance), projects, documents, audit |
| vendor_portal (B) | vendors | rfq, quotations, negotiation, purchase_orders, invoices, gst, payables | identity |
| analytics | **none** | every module it can show a figure from, through readers registered at start-up (`wire_analytics`): projects, capex, requisitions, rfq, quotations, purchase_orders, vendors, organisations | projects, access, entitlements |
| reconciliation | costing (the BOQ and what each line uses) | materials, purchase_orders, receiving — what was ordered and accepted, read through a port joined in `app/main.py` | projects, audit |

Changes from ADR-0010's original grouping (founder decision 22 Nov):
- `materials` and `services` are **separate modules** (Material Master, Service Master).
- `capex` depends on both because the setup wizard classifies BOQ lines into them.
  Each can still be licensed without `capex` (items added manually or by import).
- `projects` is a platform module (it was `core.projects` in the catalogue).
- `documents` (shared base, built by Aarya) and `ai_gateway` (Ayush) are platform modules
  consumed by everyone.
- `analytics` (built 9 Dec 2026) declares **no dependency at all**, and that is the point:
  a module may import another only as a hard dependency, so a dashboard that imported its
  dozen sources would make a dashboard licence a licence for everything it can show. Its
  readers are registered at start-up from whatever the installation has; a module that is
  absent or unlicensed simply takes its panel with it and the screen names the figure as
  missing. It owns no tables.

## Cross-workstream integration points (contracts in `API-contracts/workstream-contracts.md`)
1. RFQ → vendors: eligible vendors for categories (Layer A ∧ Layer B approved).
2. Vendor portal → quotations: sealed quotation submission, negotiation responses.
3. Purchase orders → vendor portal: PO issued / revised; portal → PO: acknowledgement.
4. Purchase orders → delivery/GRN, invoices: PO lines and quantities.
5. GRN → materials: received quantities (read model).
6. Category taxonomy shared by materials/services (**Savitri** since 26 Nov 2026) and
   vendors (Aarya) — BRG-O2. The 15 product and 12 service categories must match.
7. Project members live in `projects` (Ayush) while the Project Teams screen is Savitri's,
   so `projects` must publish an interface for it — open question O-2.
