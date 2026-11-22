# Founder-aligned Phase 0 report — revision 3

Date: 22 Nov 2026. Baseline: founder brief v2.0. Supersedes revisions 1–2.

**Status:** Phase 0 complete for everything the founder material covers. Awaiting founder
approval of this report and of the Phase 1 plan. **No application code has been written.**

## What was inspected this revision
- Repository (`claude/exciting-wright-nmaspm`, only branch; no code, schema, tests or CI).
- Journey PDF, all 33 pages; Screen Flow HTML including its node descriptions; journey
  diagram; all 40 screenshots. Approval-related screenshots (02a, 03, 04, 17a), sign-in
  (01) and project setup (07a) were enlarged and transcribed.
- No new uploads; the original application source is still absent.

**New finding:** the award/order approval ladders for all four presets are legible in
screenshot 03, so the gap previously recorded as "approval values unknown" is closed except
for one cut-off band (G1).

---

## 1. Product identity
Go Procurement Suite, a product of GoXL Consulting Solutions Pvt. Ltd., *Clarity Before
Action*. Meridian is the example buyer only. Earlier documents in this repository used
"Meridian Procurement Suite"; corrected (ADR-0001). → `founder-requirements/founder-direction.md`

## 2. Six-stage journey
Register → Fill in details → Set up project → Raise material request → RFQ to PO → Deliver
and pay, with buyer, vendor and AI/platform lanes, dependencies and status lifecycles.
→ `founder-requirements/six-stage-journey.md`

## 3. Twenty-two screen specifications
All 22 transcribed with shows/actions/rules/next, production notes where demo behaviour must
change (visible passwords, demo logins, "act on behalf", simulated responses) and gaps.
→ `founder-requirements/screen-specifications.md`

## 4. Thirteen designations
Super Admin, Project Manager, Engineering Head, Engineering Officer, Engineer-in-charge,
Department Head, Procurement Manager, Procurement Officer, Accounts/Finance, CEO, Store
Manager, Store In-charge, Vendor — plus a provider Platform Administrator, kept distinct.
→ `founder-requirements/role-permissions.md`

## 5. Approval matrix
- Requisition ladder: founder table, four presets (JM p.2–3).
- Award/order ladder: four presets transcribed from screenshot 03 — e.g. Mid-size: ≤₹10 L
  Engineering Head → Procurement Manager; ≤₹50 L + Accounts/Finance → Project Manager;
  above + Super Admin. Large: five bands from ≤₹2 L to above ₹2 Cr.
- Payment: ≤₹5 L Super Admin; above, Super Admin → CEO.
- Engine rules: ≤8 rising bands, project overrides, requester skipped, snapshot on submit,
  project-scoped steps, reject/clarify/resubmit, full audit.
→ `founder-requirements/approval-matrix.md`

## 6. Company-size presets
| Preset | Min quotes | Stock guard | Match tolerance | Optional modules |
|---|---:|---|---:|---|
| Simple (recommended) | 2 | Warn | ±2% | all on |
| Small | 2 | Warn | ±5% | 7 hidden |
| Mid-size | 3 | Block | ±2% | all on |
| Large | 3 | Block | ±1% | not shown |

## 7. Business-model behaviour
EPC (all on, "Tender & Project Plan"), Civil (no differences documented), Manufacturer
("Capex Approval and Plan"; Engineering Head substitutes for Project Manager), General
contractor (Market Rate Intelligence and Negotiation & Auction off). Implemented as
profiles; access = entitlement ∩ configuration ∩ permission.
→ `founder-requirements/business-model-variations.md`, ADR-0007

## 8. Vendor registration and approval
One global vendor profile. **Layer A** — Platform Administrator verifies identity and
compliance (Pending Verification → Approved; Suspended, Blacklisted). **Layer B** — each
buyer independently connects and approves (own categories, terms, rating, eligibility).
Eligibility = A approved ∧ B approved, re-checked at invitation, quote, award and PO.
→ ADR-0004, ADR-0003

## 9. Feature catalogue
70+ capabilities (incl. services, RA bills, ledger, TDS, retention, bank matching,
onboarding wizard, store items, site purchases, business-model variants, platform vendor
verification) mapped to 38 modules; none dropped. → `product/feature-catalogue.md`

## 10. Module ownership and dependencies
11 platform modules, 27 optional; hard dependencies vs optional integrations; manifest
per module; dependency closure worked example. → `product/feature-catalogue.md`, ADR-0010

## 11. Data model outline
Shared schema, tenant columns + RLS, integer paise, append-only audit and stock ledger,
approval-chain snapshots, DB-enforced uniqueness (challan per PO, invoice per vendor/FY,
one active negotiation round, one relationship per buyer–vendor pair).
→ `architecture/database-architecture.md`

## 12. API contract outline
`/api/v1`, typed OpenAPI, Phase 1 endpoints listed; tenant from session only; unentitled →
404; idempotency keys on quotes, POs, GRNs, payments; vendor portal with validated buyer
context. → `implementation/API-contracts/outline.md`

## 13. AI intervention points
Tender/CAPEX review; planning nudges; vendor matching; quotation comparison; invoice match
and GST checks — each with its deterministic part kept out of AI and its human gate.
→ `architecture/ai-architecture.md`

## 14. Payment and GST controls
Three-way match within preset tolerance → Verified/Mismatch; mismatch holds until corrected
or overridden with comment; GST hold blocks payment approval; manual reconciliation audited;
payment approval by band; Accounts records UTR; bank-statement matching; payments without
UTR flagged; no payment initiation. → business-rules BR-501…510, ADR-0008

## 15. Missing source materials
| Item | Blocks |
|---|---|
| Original application source (M1, M14) | Reference-matched frontend; full sidebar; tokens; breakpoints |
| Specs for 11 named screens (M5) and 6 vendor-portal tabs, service/store-item forms, receipt sub-tabs (M6) | Their phases |
| Mobile references (M7) | Visual regression |
| Full module (26) and rights (16) lists; designation defaults (M8) | RBAC seed data (Phase 1–2) |
| Civil/manufacturer profile contents (M9) | Phase 2 |
| AI golden-set documents (M11) | AI evaluation |
| Provider choices (M12); brand assets (M13) | Deployment |
→ `source-material-checklist.md`

## 16. Conflicting or incomplete requirements
| # | Issue | Location | Proposal |
|---|---|---|---|
| C1 | 3 sizes vs 4 presets | 02a vs 03 | 4 presets |
| C2 | "CMD", "Finance Officer" not among 13 designations | 02a vs JM p.2–3 | Map to Super Admin, Accounts/Finance; names renameable |
| C4 | Simple award band 3 differs | 04 vs 03/17a | Use 03/17a |
| C5/G1 | Large award band >₹2 Cr cut off | 03 vs JM p.3 | Add Super Admin |
| C6 | "Platform's Super Admin" vs buyer Super Admin | founder §8 vs §7 | Name it Platform Administrator |
| C7 | Requisition Submitted vs Approved | JM p.5 vs founder §5 | Store APPROVED, display Submitted |
| G2 | Payment ladder per preset? | JM p.3 | One default |
| G3 | Which 12 optional modules / 7 hidden | 03 | Supply list |
| — | Self-registration vs reference's owner-registers model | JM p.3, p.6 | Founder chose self-registration |
| — | Visible passwords, demo logins, act-on-behalf | 01, 05, 17a | Removed in production |
| — | TDS, retention, rounding, place of supply, PO revision, over-receipt, quote expiry rules | — | Need founder input (D31) |
→ `founder-requirements/approval-matrix.md` §5, `open-decisions.md`

## 17. Test coverage plan
Levels, test users (13 designations × 2 buyers, 3 vendors, platform admin), journeys A–G
mapped to test groups and phases, Phase 1 test list. Nothing executed yet.
→ `testing/test-strategy.md`, `traceability-matrix.md`

## 18. Recommended Phase 1 sequence
1.1 skeleton and CI → 1.2 module framework → 1.3 tenancy and RLS → 1.4 audit →
1.5 identity and OTP → 1.6 organisations with seeded presets and profiles →
1.7 access control → 1.8 entitlements and packages → 1.9 vendor two-layer foundation →
1.10 documents → 1.11 integration ports with marked simulated adapters.
Backend only; frontend waits for the original source.
→ `implementation/roadmap.md`

## Decisions needed to start Phase 1
D03b, D04, D05, D06, D09–D15 (vendor details), D28 (`main` branch). All have recommended
defaults; "accept defaults" is sufficient. D07/D08/D22 are needed before deployment, not
before coding.
