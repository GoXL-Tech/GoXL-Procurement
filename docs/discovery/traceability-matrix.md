# Traceability matrix (initial)

Links each requirement to its source, screen, owning module, planned API surface and the
tests that will prove it. **No API or test exists yet**; the API column is the planned route
prefix, and the test column names playbook scenarios (E2E-xx, SEC-xx from the testing
playbook §4–5) or new IDs to be written. Rows are added as modules are specified.

Sources: **FD** founder brief v2.0 · **EB** earlier execution brief · **IP** implementation plan · **TP** testing playbook ·
**JM** journey map · **SC** screenshot.

## Platform

| ID | Requirement | Source | Screen | Module | Planned API | Tests |
|---|---|---|---|---|---|---|
| R-001 | Buyer self-registration creates an isolated organisation and first administrator | EB §6A | Buyer registration (new) | core.identity, core.organisations | `/api/v1/auth/register/buyer` | E2E-01, SEC-T01 |
| R-002 | Vendor self-registration creates a global profile with no buyer access | EB §6B | Vendor registration (new) | vendors | `/api/v1/auth/register/vendor` | VEN-01, SEC-V01 |
| R-003 | Email ownership verified before account is usable | ADR-0002 | — | core.identity | `/api/v1/auth/verify` | AUTH-02 |
| R-004 | Tenant context comes only from the authenticated session | EB §10, TP §5 | all | core | middleware | SEC-T02 (tamper tenant id in body/header/query) |
| R-005 | Tenant A cannot read or change Tenant B data via UI, API, search, export, files, notifications, jobs | TP §5 | all | core | all | SEC-T01…T07 |
| R-006 | Disabled module: hidden nav, blocked route, blocked API (404), blocked jobs | EB §5, IP §5F | all | core.entitlements | `/api/v1/me/capabilities` | E2E-02, SEC-E01 (entitlement tampering) |
| R-007 | Package activation pulls in hard dependencies | EB §9, IP §6 | Platform admin (new) | core.entitlements | `/api/v1/platform/packages` | PKG-01…03 (Customers A, B, C) |
| R-008 | 13 designations; per-person modules, rights, project/department/site scope | JM, SC 05 | Users & Access Control | core.access | `/api/v1/access` | E2E-01, SEC-R01 |
| R-009 | Four-step company wizard; size suggests flow and org chart | JM, SC 02a–d | Company Registration | core.organisations | `/api/v1/organisation` | ORG-01 |
| R-010 | Size presets set approval bands, rules and visible modules together | JM, SC 03 | Organisation Setup | core.organisations | `/api/v1/organisation/presets` | ORG-02 |
| R-011 | Business-model profile renames screens and hides modules; cannot grant | JM, ADR-0007 | all | core.organisations | `/api/v1/me/capabilities` | ORG-03 |
| R-012 | Consequential actions audited with user and time | TP §5, SC 17 | — | core.audit | — | SEC-A01 |
| R-013 | Passwords never displayed; no impersonation switcher in production | ADR-0002 | Users & Access Control, Sign in | core.identity | — | SEC-P01 |

## Vendors

| ID | Requirement | Source | Screen | Module | Planned API | Tests |
|---|---|---|---|---|---|---|
| R-101 | Buyer approval per relationship; one buyer's approval never applies to another | EB §6D | Vendor Management | vendors | `/api/v1/vendors/relationships` | VEN-MB-01…05 (multi-buyer journey) |
| R-102 | Approve, reject with reason, request info, suspend, deactivate; history kept | EB §6C | Vendor Management | vendors | `/api/v1/vendors/relationships/{id}/actions` | VEN-02 |
| R-103 | Unapproved vendor cannot see RFQs, quote, see other vendors or POs | EB §6E | Vendor Portal | vendor_portal | `/api/v1/portal` | SEC-V01…V04, E2E-06 |
| R-104 | Vendor with several buyers sees separate contexts with no cross-leak | EB §6E | Vendor Portal | vendor_portal | `/api/v1/portal` | SEC-V05 |
| R-105 | Bank details encrypted, finance-only, audited on read | ADR-0004 | Vendor Management | vendors | — | SEC-V06 |
| R-106 | Duplicate registration blocked on GSTIN | ADR-0004 | Vendor registration | vendors | — | VEN-03 |
| R-107 | Platform Administrator verifies global vendor profile (Layer A); eligibility needs Layer A and Layer B approved | Founder v2.0 §8 | Vendor verification queue (new) | vendors | `/api/v1/platform/vendors` | VEN-MB-01…05, VEN-04 |
| R-108 | Approval defaults per preset seeded exactly as founder matrix | Founder v2.0 §6 | Approval Workflow Setup | core.workflow | `/api/v1/workflows` | APR-01…xx |
| R-109 | Business-model profile: GC hides Market Rate Intelligence and Negotiation | Founder v2.0 §9 | all | core.organisations | `/api/v1/me/capabilities` | BM-01…04 |

## Procurement flow (stages 3–6)

| ID | Requirement | Source | Screen | Module | Planned API | Tests |
|---|---|---|---|---|---|---|
| R-201 | Project setup: model, BOQ/tender upload, CAPEX, departments (shares total 100%) | JM, SC 07a–d | Project & CAPEX Setup | core.projects, budgets | `/api/v1/projects` | PRJ-01 |
| R-202 | Requisition value picks the approval chain; requester's own role skipped | JM, SC 12 | Material Requisitions | requisitions, core.workflow | `/api/v1/requisitions` | E2E-03, E2E-04 |
| R-203 | Stock guard: justification required; warn or block by preset | JM | Material Requisitions | requisitions | — | REQ-02 |
| R-204 | RFQ needs ≥2 vendors; Officer's RFQ waits for Manager release | JM, SC 13a | RFQ Management | rfq | `/api/v1/rfqs` | E2E-05 |
| R-205 | Only approved and invited vendors can open an RFQ | EB §6E, TP E2E-06 | Vendor Portal | rfq, vendor_portal | — | E2E-06 |
| R-206 | Quotes sealed; revision only within a negotiation round; submission idempotent | JM, SC 14b | Vendor Portal | quotations | `/api/v1/portal/quotations` | E2E-06, QUO-02 |
| R-207 | Landed-cost ranking L1/L2/L3 is deterministic and reproducible | TP E2E-08, IP §7 | AI Quotation Comparison | comparison | `/api/v1/comparisons` | E2E-08, CALC-01 |
| R-208 | Award not to L1 requires a reason; minimum quotation count enforced | JM | AI Quotation Comparison | comparison | — | CMP-02 |
| R-209 | One negotiation round at a time; internal target hidden from vendors | JM | Negotiation & Auction | negotiation | `/api/v1/negotiations` | NEG-01, SEC-V07 |
| R-210 | Order approval by value band; final approval generates PO | JM, SC 17 | Approval Workflow | core.workflow, purchase_orders | — | E2E-09 |
| R-211 | PO versioned; vendor acknowledgement recorded | TP E2E-09 | POs, Delivery & Invoices | purchase_orders | `/api/v1/purchase-orders` | E2E-09 |
| R-212 | Partial receipt, rejection, shortage reconcile; stock updated exactly once; duplicate challan refused | TP E2E-10, JM | Receive Material | grn, inventory | `/api/v1/grns` | E2E-10 |
| R-213 | 3-way match within tolerance; mismatch holds; override needs comment; duplicate invoice blocked | TP E2E-11, JM | POs, Delivery & Invoices | invoices | `/api/v1/invoices` | E2E-11 |
| R-214 | GST hold blocks payment approval; simulated GST data marked | JM, ADR-0009 | GST Verification | gst | `/api/v1/gst` | E2E-12 |
| R-215 | Payment approval by amount band; accountant records UTR; no bank initiation | JM, ADR-0008 | Party Ledger & Payments | payables | `/api/v1/payments` | E2E-12 |
| R-216 | Bulk order allocations and call-offs cannot exceed ordered/allocated quantity | TP E2E-13 | Bulk Orders & Call-offs | bulk_orders | `/api/v1/bulk-orders` | E2E-13 |
| R-217 | Deadline, overdue, low-stock, mismatch notices reach the right scoped recipients once | TP E2E-14 | Notification Center | core.notifications | — | E2E-14 |

## AI

| ID | Requirement | Source | Module | Tests |
|---|---|---|---|---|
| R-301 | All AI through the gateway with provider, model, prompt version, schema, provenance, confidence | IP §7, EB §11 | core.ai_gateway | AI-01 |
| R-302 | Extraction keeps the original, shows source and confidence, allows correction | TP E2E-07 | quotations, tender_planning | E2E-07 |
| R-303 | AI never approves, awards, releases a PO or pays | EB §11 | all | SEC-AI01 (no AI principal holds these permissions) |
| R-304 | Provider outage falls back to manual entry | TP §7 | core.ai_gateway | AI-02 |
| R-305 | Golden-set evaluation with agreed thresholds | TP §7 | core.ai_gateway | AI-EVAL (needs M11) |

## Gaps in this matrix

Requirements for the 11 unspecified screens cannot be written yet (see
`source-material-checklist.md`, M5).
