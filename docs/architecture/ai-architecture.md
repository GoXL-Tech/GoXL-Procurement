# AI architecture

Status: proposed. Provider not chosen (D24).

## Five founder-defined intervention points (founder brief §10; JM p.1)

| # | Point | Stage | Capability id | Input | Output | Human gate | Deterministic part (never AI) |
|---|---|---|---|---|---|---|---|
| 1 | Tender and CAPEX review | 3 | `tender.review.v1`, `boq.extract.v1` | Tender PDF/Word, BOQ Excel/CSV | Clauses (LD, price variation, completion period, defect liability, EMD) with page refs; BOQ lines; CAPEX-vs-reference flags | Team marks each condition reviewed; BOQ reviewed in setup step 3 | Tender value, CAPEX after target saving, department allocation |
| 2 | Procurement planning nudges | 4 | `planner.scan.v1` | Plan items, lead times, need dates, requisition status | Items to requisition now, with reason | Engineer raises the requisition | Release-by date = need date − lead time; LD exposure 0.5%/week capped 5% |
| 3 | Vendor matching for RFQs | 5 | `rfq.match_vendors.v1` | Requisition category, project state, eligible vendors, buyer's own history | Ranked suggestions with "why matched" | Procurement selects vendors (≥2) | Eligibility filter (Layer A + B approved, not suspended) applied **before** AI sees the list |
| 4 | Quotation comparison | 5 | `quotation.extract.v1`, `comparison.advise.v1` | Vendor PDF/Excel quotes; computed comparative statement | Extracted lines with source/confidence; recommendation narrative | Reviewer accepts extraction; approver awards with justification | Landed cost, ranking, variance, savings, tender/CAPEX flags, weighted score |
| 5 | Invoice 3-way match and GST checks | 6 | `invoice.extract.v1`, `gst.explain.v1` | Invoice documents; match and GSTR-2B results | Extracted invoice fields; plain-language explanation of mismatches | Finance verifies, overrides with comment, holds or releases | Match within tolerance; GSTR-2B reconciliation |

Plus the AI Procurement Assistant ("Ask AI"), unspecified in the reference (M5): read-only,
answers from the user's own permitted data through read models.

## Gateway contract
Modules call `ai_gateway.run(capability, inputs)`; they never import a provider SDK.
The gateway provides provider adapters, model configuration per capability, versioned
prompt templates, JSON-schema validated output, timeout and retry policy, cost and usage
metering per organisation, provenance records (`ai_requests`, `ai_results`), confidence,
source references, and a review record of human edits.

## Hard rules
1. AI never approves vendors, awards, issues POs or other commitments, or releases payment.
   No AI principal holds those permissions (test SEC-AI01).
2. AI never produces a financial figure that is stored as authoritative.
3. Low confidence or provider failure → manual entry path, never a silent default.
4. Every AI output shown to a user is labelled as AI-generated; simulated output is
   labelled "simulated".
5. Documents may contain adversarial instructions; extraction prompts treat document text
   as data and outputs are schema-validated.
6. Golden-set evaluation per capability with thresholds agreed with the founder before
   launch (needs M11).
