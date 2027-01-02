# Module specification — `ai_gateway` (platform)

Owner: Ayush · Consumers: capex (tender extraction), quotations (quote extraction,
comparison advice), rfq (vendor matching), invoices / gst (Aarya, invoice extraction and
explanations), ai_assistant · Status: **built (Y5, Dec 2026)** — the module and the
deterministic parsing library are in place and tested; **`capex` is the first consumer**
(tender condition extraction, Y7, 8 Dec), and no provider produces values (see *What is
deliberately absent* below).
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

### The parsing library, as built
`app/integrations/parsing`:

- `read_table(data, filename)` — CSV and the first worksheet of an .xlsx. **Re-exported**
  from `app.core.sheets`, which already serves the BOQ import, the Material Master and the
  GSTR-2B upload; there is one spreadsheet reader in this system, not two.
- `read_text(data, filename)` — text from a PDF (`pypdf`) or a .docx (zip + XML, standard
  library). Each piece comes back as a `Fragment(kind, number, text)` — a PDF page, a DOCX
  paragraph — so an extraction can record *where* a value was found and a reviewer can go
  and look. A page with no text keeps the real numbers of the pages around it.
- `read_sheet` / `read_any` — a table rendered as addressable text, one fragment per row,
  and a dispatcher over all four types. A vendor's quotation arrives as a spreadsheet about
  as often as a PDF, and a reader that only took PDFs would have silently ignored it.

Two things it does not do, on purpose:

- **No OCR.** A scanned PDF has no text layer; it comes back with no fragments and a note
  saying so, so the caller falls back to manual entry. It is not an error — a scan is an
  ordinary tender document — and it is not an empty string a caller could read as "the
  document is blank". No OCR provider has been chosen.
- **No interpretation.** Which paragraph is the liquidated-damages clause is a question for
  `ai_gateway` or a person.

A .docx carrying a document-type or entity declaration is refused *before* any XML parsing,
and only `word/document.xml` is read; headers, footers, footnotes, endnotes and comments are
named in the result's `note` as not read, so nobody assumes the whole file was covered.

## Capabilities registry
Modules call named, versioned capabilities, never a provider
(`app/platform/ai_gateway/capabilities.py`). Each entry declares the **entitlement
capability of the asking module** that gates it, its prompt version, and pydantic models for
its inputs and its output:

| Capability | Gated on | Output |
|---|---|---|
| `tender.extract_conditions.v1` | `capex.setup` | the conditions that matter for buying, each as the tender's own wording, with a suggested risk, comment and action |
| `quotation.extract.v1` | `quotations.core` | quotation lines, each figure as written |
| `invoice.extract.v1` | `payables.ledger` | invoice header fields, as written |
| `rfq.match_vendors.v1` | `rfq.core` | the already-eligible vendors in an order, with a reason each |
| `comparison.advise.v1` | `quotations.core` | a narrative and what is worth weighing |

A platform module declares no capabilities of its own, so the gate has to be the asking
module's: a company that has not licensed Quotations cannot have `comparison.advise.v1` run
in its name. It is checked at `submit` **and again before the provider is called**, because
a submitted request is not a promise — the same re-check the job runner does.

Two of the AI hard rules live in the shapes themselves rather than in a comment:

1. **Every extracted figure is a string, exactly as the document spelled it.** The gateway
   never produces a number that is stored as authoritative. The landed rate, the L1
   ranking and the totals are deterministic code in the owning modules.
2. **Nothing here chooses.** `comparison.advise.v1` has no "recommended vendor" field.

Whatever a provider returns is validated against the output model before it is stored, with
`extra="forbid"`: a provider that invents a key produces a *rejected* result, not a silently
widened record. That is also what makes a provider interchangeable and an adversarial
document harmless — text in a tender cannot talk its way into a field nobody declared.

## Public interface
```python
catalogue() -> list[dict]                                  # what may be asked, and by whom
submit(db, *, capability, org_id, requested_by, inputs,
       document_ids=()) -> AiRequestRef                    # returns at once, status "queued"
run(db, request_id) -> AiResult | None                     # the worker step; idempotent
result(db, request_id) -> AiResult | None                  # validated output + provenance
usage(db, org_id) -> dict                                  # requests and cost (R-301)
```
`AiResult` = output (schema-validated), per-field confidence and source reference
(document, page), provider, model, prompt version, `simulated` flag, `method = "ai"`,
note, latency, cost.

`result(...).output` is `None` whenever nothing usable was produced — no provider, a
refusal, a schema failure — and `note` says why in words a screen can show. A caller must
handle that case, because with no provider configured it is the *only* case.

**Deviation from this specification's first draft:** it said "async through jobs". The
gateway instead exposes its own `run`, for two reasons. `@job(name, *, capability)` binds
one capability per handler, while the AI gate differs per capability, so the gateway would
have had to re-check the entitlement itself anyway; and no queue transport exists yet —
nothing uses `jobs` in anger. `run` is idempotent, so a worker that retries a request
already answered changes nothing and does not call the provider twice. **What drives `run`
in a deployment is open, and it is the same open question as the event relay's `drain()`:
one deployment decision, not two.**

## Tables (owned)
| Table | Columns |
|---|---|
| `ai_requests` | id, org_id, capability, **requires**, provider, model, prompt_version, simulated, document_ids, **inputs**, status (`queued`/`done`/`failed`), **note**, requested_by, created_at, **answered_at**, latency_ms, cost_micro |
| `ai_results` | request_id, org_id, output jsonb (validated), confidences jsonb, sources jsonb, created_at |

`requires` is recorded so a request can be read back against the licence that allowed it;
`inputs` and `note` so a result can be judged months later and a failure can be explained
to the person who has to type the values instead. `(status = 'queued') = (answered_at IS
NULL)` is a check constraint.

Both tables are append-only for the application role. It may `INSERT` and `SELECT`; the only
`UPDATE` it holds is a **column grant** on a request's outcome (`status`, `note`,
`answered_at`, `latency_ms`, `cost_micro`), and a statement trigger forbids any `UPDATE` or
`DELETE` on `ai_results`. So the capability, the provider, who asked and which documents
went in cannot be rewritten after the fact, and nothing can rewrite what a model said.

Because the provenance is immutable, a request records the provider it was asked under, and
`run` refuses to answer it if the installation has since been switched to a different
provider: it fails with "ask again" rather than store one provider's answer under another's
name, or an unsimulated answer marked `simulated`.

Human review (accept / correct / reject per field) is recorded by the **consuming module**
on its own records, with the reviewer and the accepted value; the gateway keeps what the
model said. Mixing the two into one row would lose the comparison that matters: this is what
it suggested, that is what a person decided.

## Endpoints
`GET /ai/capabilities`, `GET /ai/requests/{id}`, `GET /ai/usage` — read-only, buyer
companies, their own rows under RLS, no permission to hold.

**There is deliberately no endpoint that asks for an AI run.** The gateway knows the
company's licence, not who inside it may spend the company's AI budget; a public `submit`
would let any user of a licensed company run any capability whatever their role. The owning
module calls `submit` inside its own route, after its own permission check. A test holds
that no POST exists here.

## Providers
Port `AiProvider` in `app/integrations/ai.py`. Two adapters:

- **`none`** — nothing is configured. Every call is "no extraction available". This is the
  production-safe default, and the right one: the AI hard rules require the manual path
  whenever a provider is absent.
- **`simulated`** — development and demos. It returns **no values at all by default**,
  because a simulated extraction that looks real is how a demo becomes a promise. Fixtures
  come back only when the installation sets `GOXL_AI_FIXTURES=true`, every fixture value
  says in its own text that it is an example, and a fixture is validated against the
  capability's schema like any other provider's output — a test holds that for all five.
  `rfq.match_vendors.v1` has **no** fixture: a suggestion there names real vendor companies,
  and inventing an order over them, even in a demo, is a statement about those companies.
  So the eligible vendors come back in the order the caller already had them, each saying
  plainly that nothing was ranked.

`validate_for_environment` refuses production with `GOXL_AI_PROVIDER=simulated` and with
`GOXL_AI_FIXTURES` switched on, the same guard as messaging and tax identity.

Choosing a real provider (and its cost and data-residency terms) is decision **D24** —
**no paid provider is integrated without approval**. A real adapter implements
`AiProvider` and is added to `build_provider`; the registry, the schemas, the provenance
records and the review flow do not change.

## Safety
Document text is parsed deterministically and handed to the provider as **data**
(`AiCall.documents`), never spliced into an instruction, and the answer is schema-validated
before anybody sees it. A document can carry adversarial instructions; it is treated as a
quotation of what somebody sent us, not as something to obey. Documents are read through
`documents.public.read_bytes`, which serves only the owning module, and the owning module is
**derived from the capability's own gate** rather than taken from the caller — so a
capability cannot reach another module's files by naming a document id. A document that
cannot be read is left out rather than failing the request, so a tender pack of five files
is still read when one of them is a scan. Failures and low confidence fall back to manual
entry; AI never approves, awards, commits or pays (unchanged from ai-architecture.md).

## What is deliberately absent
- **Three of the four consumers are not wired.** Tender reading in `capex` went in on
  8 Dec (Y7) and is the worked example: it records every suggestion as *pending*, keeps the
  model's wording when a reviewer corrects it, and works with no provider at all. Comparison
  advice and quote extraction in `quotations` and vendor matching in `rfq` are still each
  the owning module's piece of work, and each needs its own review-and-accept flow on its
  own records.
- **No provider produces values**, so today every capability falls back to manual entry.
  That is D24, not a gap in this module.
- **No golden-set evaluation.** Measuring extraction accuracy against a labelled set is
  M11, and it needs real documents the founder has not supplied.
- **No per-tenant demo flag.** The specification said "in a tenant flagged as demo";
  nothing in this system flags a tenant as a demo, and inventing one is a product decision.
  `GOXL_AI_FIXTURES` is per installation and stands in for it: a demo runs on its own
  installation, and production refuses the flag outright.
- **No worker loop.** As above: the same deployment decision as the relay's `drain()`.

## Tests

46 tests (33 for the gateway, 13 for the parsing library); the whole suite is 1044.
`tests/test_ai_gateway.py` and `tests/test_parsing.py`: the catalogue names a capability and
version and never a prompt; every capability's gate is a real capability of a real module
(this test caught `payables.view`, which is a *permission*); nothing recommends a vendor and
no extracted field is a number; an unlicensed company gets nothing, and a licence that lapses
between the ask and the run stops the provider call; inputs are validated before anything is
recorded; provenance is written before any answer; output that does not fit the schema, a
provider that crashes and a provider that returns nothing all end as recorded failures whose
note says to enter the values by hand; a provider swapped between the ask and the run is
refused rather than mislabelled; running the same request twice calls the provider
once; another company's request is not there, over the service or the API; document text
reaches the provider as parsed fragments with their page numbers; a document of another
module is not read; a scan is skipped so the rest of a pack is still read; the application
role can rewrite neither what a model said nor what was asked; usage counts what was asked
and what it cost; fixtures fit their schemas and name themselves examples; production refuses
the simulated provider and the fixtures flag; and there is no POST endpoint.
