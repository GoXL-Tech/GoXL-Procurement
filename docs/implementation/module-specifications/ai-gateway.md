# Module specification — `ai_gateway` (platform)

Owner: Ayush · Consumers: capex (tender extraction), quotations (quote extraction,
comparison advice), rfq (vendor matching), invoices / gst (Aarya, invoice extraction and
explanations), ai_assistant · Status: specification for review.
Founder approval 22 Nov 2026: provider-independent; deterministic parsing distinguished
from AI suggestions; simulated results labelled, human-reviewed and refused in production;
**no paid AI provider without approval**.

## Two separate things
| | Deterministic parsing | AI suggestions |
|---|---|---|
| What | CSV / XLSX rows, text from PDF and DOCX | Interpreting text: clauses, fields, recommendations |
| Where | `app/integrations/parsing` (pure library, no network) | `ai_gateway` |
| Label in data and UI | `method = deterministic` | `method = ai`, plus `simulated = true/false` |
| Can fill a field directly | Yes, as parsed (still reviewable) | **Never** — always a suggestion awaiting human review |

## Capabilities registry
Modules call named, versioned capabilities, never a provider:
`tender.extract_conditions.v1` (completion period, LD, defect liability, EMD),
`quotation.extract.v1`, `invoice.extract.v1`, `rfq.match_vendors.v1`,
`comparison.advise.v1`. Each declares an input type and a JSON output schema.

## Public interface
```python
submit(db, *, capability, org_id, requested_by, inputs: dict,
       document_ids: list[uuid]) -> AiRequestRef          # async through jobs
result(db, request_id) -> AiResult | None                 # validated output + provenance
```
`AiResult` = output (schema-validated), per-field confidence and source reference
(document, page), provider, model, prompt version, `simulated` flag, latency, cost.

## Tables (owned)
| Table | Columns |
|---|---|
| `ai_requests` | id, org_id, capability, provider, model, prompt_version, document_ids, status (`queued`/`done`/`failed`), simulated, requested_by, created_at, latency_ms, cost_micro |
| `ai_results` | request_id, output jsonb (validated), confidences jsonb, sources jsonb |

Human review (accept / correct / reject per field) is recorded by the **consuming module**
on its own records, with the reviewer and the accepted value; the gateway keeps what the
model said.

## Providers
Port `AiProvider`. Only a **simulated** adapter is built now:
- returns **no values by default** ("no extraction available"); in a tenant flagged as
  demo it may return fixture suggestions, each marked `simulated`;
- every result has `simulated = true`, shown as "Simulated — not AI";
- `validate_for_environment` refuses production with the simulated provider for any
  enabled AI capability (same guard as messaging);
- choosing a real provider (and its cost and data-residency terms) is decision D24 —
  **no paid provider is integrated without approval**.

## Safety
Document text is treated as data (prompt-injection resistant templates, output schema
validation); failures and low confidence fall back to manual entry; AI never approves,
awards, commits or pays (unchanged from ai-architecture.md).

## Tests
Simulated results flagged and never auto-applied; production refuses simulated provider;
schema-invalid provider output rejected; tenant isolation of requests and results;
consumer review recorded separately from provider output.
