# Screen inventory

Founder's 22 specified screens are transcribed in
`docs/founder-requirements/screen-specifications.md`.

Source: 40 reference screenshots (`docs/reference/screens/`), the journey PDF and the
implementation plan. **Not** derived from prototype source, which has not been supplied.

- Evidence **S** = screenshot and written spec. **N** = name only: no screenshot, no spec.
- † = sidebar position inferred; every screenshot is cut off below "Bulk Orders & Call-offs".
- The journey PDF says the reference has 33 screens. 34 names appear below plus Sign in, so
  at least one is probably a tab of another screen. Only the source can settle this.
- Module IDs are defined in `feature-catalogue.md`.

| # | Group | Screen | Ev. | Owning module | Also uses | Screenshots |
|---|---|---|---|---|---|---|
| 1 | — | Sign in | S | core.identity | — | 01 |
| 2 | — | Buyer registration (public) | new | core.identity, core.organisations | — | none — new requirement |
| 3 | — | Vendor registration (public) | new | vendors | core.identity | none — new requirement; form fields in 06a |
| 3a | Platform | Vendor verification queue (Layer A) | new | vendors | core.admin | none — founder brief §8 |
| 4 | Overview | CEO Summary | N | analytics | all entitled | — |
| 5 | Overview | Dashboard (per role) | N | analytics | all entitled | — |
| 6 | Overview | Department Views | S | analytics | core.projects, budgets, requisitions | 09 |
| 7 | Plan & Request | Tender & Project Plan | S | tender_planning | core.documents, core.ai_gateway | 11b |
| 8 | Plan & Request | AI Procurement Planner | S | procurement_planner | core.notifications, core.ai_gateway | 11 |
| 9 | Plan & Request | Projects & Budget | N | budgets | core.projects | — |
| 10 | Plan & Request | Material Master | S | materials | — | 10 |
| 11 | Plan & Request | Service Master | S | materials | — | 10b |
| 12 | Plan & Request | Material Requisitions | S | requisitions | core.workflow, inventory | 12, 12a |
| 13 | Source | Vendor Management | S | vendors | — | 06, 06a |
| 14 | Source | RFQ Management | S | rfq | vendors, core.ai_gateway | 13, 13a |
| 15 | Source | AI Quotation Comparison | S | comparison | quotations, market_intelligence | 15 |
| 16 | Source | Market Rate Intelligence | N | market_intelligence | — | — |
| 17 | Source | Negotiation & Auction | S | negotiation | comparison | 16 |
| 18 | Approve & Buy | Approval Workflow | S | core.workflow | — | 17, 17a |
| 19 | Approve & Buy | Bulk Orders & Call-offs | N | bulk_orders | purchase_orders | — |
| 20 | Approve & Buy † | POs, Delivery & Invoices | S | purchase_orders | delivery, grn, invoices | 18, 18a, 18b |
| 21 | Approve & Buy † | Receive Material (Challan & GRN) | S | grn | delivery, inventory, site_purchases | 19 |
| 22 | Approve & Buy † | Service Orders | N | service_orders | — | — |
| 23 | Approve & Buy † | GST Verification | S | gst | invoices | 20 |
| 24 | Approve & Buy † | Bills & Payables | S | payables | — | 21 |
| 25 | Approve & Buy † | Party Ledger & Payments | S | payables | bank_reconciliation | 22, 22a |
| 26 | Approve & Buy † | Inventory & Assets | N | inventory | assets | — |
| 27 | Insights | Analytics & Reports | N | analytics | — | — |
| 28 | Insights | Past Data & Forecast | N | forecasting | — | — |
| 29 | Insights | Notification Center | N | core.notifications | — | — |
| 30 | Insights | AI Procurement Assistant | N | ai_assistant | — | "Ask AI" button only |
| 31 | Super Admin | Company Registration & Org Chart | S | core.organisations | core.workflow | 02, 02a–02d |
| 32 | Super Admin | Organisation Setup & Rules | S | core.organisations | core.entitlements | 03 |
| 33 | Super Admin | Project & CAPEX Setup | S | core.projects | budgets, tender_planning | 07a–07d |
| 34 | Super Admin | Project Teams | S | core.projects | core.access | 08 |
| 35 | Super Admin | Users & Access Control | S | core.access | — | 05 |
| 36 | Super Admin | Approval Workflow Setup | S | core.workflow | — | 04 |
| 37 | Vendor side | Vendor Portal (8 tabs) | S | vendor_portal | rfq, quotations, purchase_orders, invoices, gst | 14, 14a, 14b |

## Screens with no specification (11)

CEO Summary, Dashboard, Projects & Budget, Market Rate Intelligence, Bulk Orders & Call-offs,
Service Orders, Inventory & Assets, Analytics & Reports, Past Data & Forecast, Notification
Center, AI Procurement Assistant.

These cannot be built to "same as reference" until the prototype source or screenshots and
written behaviour are supplied. Their behaviour must not be invented.

## Screens the reference does not have (new requirements)

Public buyer registration, public vendor registration, vendor application review
(documents, request more information, history), a vendor's multi-buyer relationship view,
platform administration (tenants, packages, entitlements). These need design approval
because there is no reference to match; they should reuse the reference's existing
components (the registration wizard and the Register vendor form are the closest patterns).

## Partial evidence inside specified screens

| Item | What is known | What is missing |
|---|---|---|
| Vendor Portal tabs: Negotiation, Purchase orders, Invoices, Service orders, My statement, GST filing | Tab names; written summary | No screenshots of six of the eight tabs |
| Material Requisitions: service and small-store-item forms | Type picker (12a) | The two forms |
| Receive Material: Service GRN, Site purchases, In-charge confirmation | Tab names, field list | Tab contents |
| Delivery & GRN tab | Screenshot 18b | — |
| Access Control: Designation defaults tab | Tab name | Contents; full list of 26 modules and 16 rights |
| Mobile layout of every screen | Nothing | All 390×844 baselines |
