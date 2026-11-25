# Feature catalogue and module map

Owners per module: `docs/implementation/ownership-register.md` (ADR-0015). Status: **accepted as engineering baseline** (founder brief v2.0 §9, ADR-0010). Reconciled
with the founder's screens in revision 3: platform vendor verification added; reference
"optional module" switch list still unknown (G3).

## Capabilities versus modules

The execution brief lists 70 catalogue items. They are kept here in full as **capabilities**
— the things a customer buys and a salesperson ticks. They are not all separate **modules**
— units of code with their own tables, migrations, routes and tests.

Reason: several items are one bounded context seen from different angles. "Vendor
Registration", "Vendor Approval" and "Buyer–Vendor Relationship Management" share one
aggregate; "Three-Way Matching" is the core rule of "Invoice Verification". Splitting them
into separately migrated modules would force the cross-module table access the independence
rules forbid. The proposal is 11 platform modules (always present) and 27 optional modules,
with every one of the 70 capabilities mapped to exactly one owner. Capabilities inside a
module can still be switched individually by feature flag.

Evidence column: **S** screenshot and spec · **P** partial (named or visible as a field,
tab or permission) · **N** screen name only · **F** founder brief v2.0 only · **B** earlier
execution brief only, nothing in the founder sources.

## Platform modules (always installed, not sold separately)

| Module | Capabilities (brief no.) | Evidence | Notes |
|---|---|---|---|
| core.identity | 1 Authentication and Registration | S sign-in; F self-registration with email or mobile OTP | Reference has owner-created logins only; founder requires self-registration |
| core.organisations | 2 Organisation Onboarding, 3 Organisation Setup, 4 Multi-Tenant Management, 9 Company Configuration, 67 Procurement Policy Configuration | S | Size wizard, presets, rules, business-model profile |
| core.access | 5 Users and Access Control, 6 Roles and Permissions | S | 13 designations; project, department, site scope |
| core.projects → `projects` (platform, ADR-0015) | 7 Project and Site Management, 8 Department Management | S | Projects, departments, members; sites and stores later (BRG-P12) |
| core.entitlements | 10 Module Registry and Entitlements | B | Manifests, packages, dependency closure |
| core.audit | 11 Audit Log | P | "Complete audit trail" on Approval Workflow |
| core.notifications | 12 Notification Centre, 68 Notification Configuration | N | |
| core.workflow | 38 Approval Workflows, 65 Workflow Configuration, 66 Approval Configuration | S | One engine, three ladders |
| core.documents | (supports 64) | P | File storage, access control, virus/type checks |
| core.ai_gateway | 64 Document Intelligence | B | Extraction capabilities are requested by modules |
| core.admin | 69 Integration Configuration, 70 System Administration | B | Provider settings; platform administration |

## Optional modules

| Module | Capabilities (brief no.) | Evidence | Hard dependencies | Optional integrations |
|---|---|---|---|---|
| budgets | 18 Projects and Budgets, 19 CAPEX Planning | N / S (CAPEX in setup) | — | tender_planning |
| tender_planning | 16 Tender and Project Planning | S | — | core.ai_gateway |
| procurement_planner | 17 AI Procurement Planner | S | materials | requisitions, tender_planning |
| materials | 21 Material Master | S | — | capex, purchase_orders, grn (events) |
| services | Service Master (screen 10) | S | — | capex, service orders (events) |
| requisitions | 22 Material Requisitions, 23 Service Requisitions, 24 Small Store Items | S / P / P | materials | inventory (stock guard), procurement_planner |
| site_purchases | 25 Site Purchases | P | materials | inventory, payables |
| vendors | 26 Vendor Management, 27 Vendor Registration, 28 Vendor Approval (Layer A platform verification and Layer B buyer approval), 29 Buyer–Vendor Relationship Management, 37 Vendor Performance | S / S / S / B / P | — | — |
| vendor_portal | 30 Vendor Portal | S | vendors | rfq, quotations, negotiation, purchase_orders, service_orders, invoices, gst, payables |
| rfq | 31 RFQ Management | S | vendors, materials | requisitions, vendor_portal |
| quotations | 32 Vendor Quotation Submission, 33 AI Quotation Extraction | S / B | rfq | vendor_portal, core.ai_gateway |
| comparison | 34 AI Quotation Comparison | S | quotations | market_intelligence, core.ai_gateway |
| market_intelligence | 35 Market Rate Intelligence | N | materials | — |
| negotiation | 36 Negotiation and Auction | S | comparison | vendor_portal |
| bulk_orders | 39 Bulk Orders and Call-offs | N | purchase_orders | rfq |
| purchase_orders | 40 Purchase Orders | S | vendors, materials | comparison (award), requisitions |
| service_orders | 41 Service Orders, 42 Contractor Running Account Bills | N / P | vendors, materials | payables |
| delivery | 43 Delivery Management | S | purchase_orders | vendor_portal |
| grn | 44 Goods Receipt Notes, 45 Quality Inspection | S / P | purchase_orders | delivery, inventory, service_orders |
| inventory | 46 Inventory Management, 48 Material Returns, 49 Stock Transfers | N / B / P | materials | grn |
| assets | 47 Asset Management | N | materials | inventory |
| invoices | 50 Invoice Verification, 51 Three-Way Matching | S | purchase_orders, grn | — |
| gst | 52 GST Verification | S | invoices | vendor_portal |
| payables | 53 Bills and Payables, 54 Party Ledger, 55 TDS Management, 56 Retention Management, 58 Payment Tracking | S | invoices | service_orders, site_purchases |
| bank_reconciliation | 57 Bank Statement Matching | S | payables | — |
| analytics | 13 CEO Summary, 14 Dashboard, 15 Department Views, 59 Analytics and Reports, 61 Procurement Performance, 62 Spend Analysis | N / N / S / N / B / B | — | reads published read models of every entitled module |
| forecasting | 20 Procurement Forecasting, 60 Past Data and Forecasting | B / N | purchase_orders | analytics |
| ai_assistant | 63 AI Procurement Assistant | N | — | every entitled module, through read models |

All 70 capabilities are mapped. None was dropped.

## Coverage of the items the first plan missed

| Item from discovery | Now owned by |
|---|---|
| Services and service orders | materials (Service Master), requisitions (service requisitions), service_orders, grn (service GRN) |
| Contractor running-account bills | service_orders |
| Party ledger | payables |
| TDS | payables |
| Retention | payables |
| Bank-statement matching | bank_reconciliation |
| Company onboarding wizard | core.organisations |
| Small store items | requisitions |
| Site purchases | site_purchases |
| Business-model variants | core.organisations (profile), ADR-0007 |

## Dependency closure — worked example

The brief's Customer A buys: Vendor Management, RFQ Management, Quotation Comparison,
Purchase Orders, GRN.

- Selected: vendors, rfq, comparison, purchase_orders, grn.
- Closure adds: **materials** (needed by rfq and purchase_orders) and **quotations**
  (needed by comparison).
- Not added: requisitions, so RFQs must be creatable without a requisition; vendor_portal,
  so the buyer must be able to enter a vendor's quotation on the vendor's behalf; inventory,
  so a GRN must complete without a stock movement.

Each "not added" line is a real design constraint on the module, and each becomes a
package-composition test.

## Capabilities with no reference at all (B)

Self-registration, buyer–vendor relationship view, AI quotation extraction from uploaded
files, material returns, procurement performance, spend analysis, document intelligence,
integration configuration, platform administration. These need a short written requirement
each before they are built; the reference cannot be consulted for them.

## Business-model defaults (ADR-0007)

| Capability | EPC | Civil | Manufacturer | General contractor |
|---|---|---|---|---|
| Market Rate Intelligence | on | unknown | unknown | **off** |
| Negotiation & Auction | on | unknown | unknown | **off** |
| Tender & Project Plan label | "Tender & Project Plan" | unknown | "Capex Approval and Plan" | unknown |
| All other capabilities | on | unknown | unknown | unknown |

"Unknown" defaults to *on* in seed data until the founder supplies the list (D21).
