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

Plus the AI Procurement Assistant ("Ask AI"), unspecified in the reference (M5): it
answers from the user's own permitted data through read models.

## Gateway contract
Modules name a capability and a version; they never import a provider SDK. **Built 8 Dec
2026** (Y5, `module-specifications/ai-gateway.md`):

```python
submit(db, *, capability, org_id, requested_by, inputs, document_ids=()) -> AiRequestRef
run(db, request_id) -> AiResult | None      # the worker step, idempotent
result(db, request_id) -> AiResult | None
usage(db, org_id) -> dict
```

`submit` and `run` are separate because a provider call is a network call and no screen
should wait on one inside a business transaction. What drives `run` in a deployment is open,
and it is the same open question as the event relay's `drain()`.

In place: provider adapters behind a port, schema-validated output (a provider that invents
a key is a *rejected* result), cost and usage metering per organisation, provenance records
(`ai_requests`, `ai_results`, append-only for the application role), per-field confidence and
source references, and the entitlement gate — each capability is gated on the **asking**
module's licence, since a platform module declares no capability of its own.

Five of the seven capabilities in the table above are registered:
`tender.extract_conditions.v1`, `quotation.extract.v1`, `invoice.extract.v1`,
`rfq.match_vendors.v1` and `comparison.advise.v1`. `planner.scan.v1` and `gst.explain.v1`
are not, and neither is the Assistant's: `procurement_assistant` (29 Dec 2026) answers by rule and
calls no model. It may do three small tasks once the person confirms, as that person; none
approves, awards, orders or pays.

Not built, and each for a reason rather than an oversight:

- **No prompt templates and no per-capability model configuration.** There is no provider to
  write them for: D24 is open and no paid provider is integrated without approval. Only the
  prompt *version* exists, recorded on every request so a result can be read back against
  the wording that produced it.
- **No timeout or retry policy.** Same reason; a retry budget is a property of the provider
  that was chosen. `run` is idempotent, so a retry is safe when there is something to retry.
- **No review record of human edits in the gateway.** This one is a deliberate split, not a
  gap: the acceptance belongs on the consuming module's own record, against its own business
  object, with the reviewer and the accepted value. The gateway keeps only what the model
  said, so the two can be compared later — this is what it suggested, that is what a person
  decided. Mixing them into one row would lose exactly that.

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
