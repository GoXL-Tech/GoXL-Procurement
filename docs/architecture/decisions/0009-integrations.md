# ADR-0009: Real versus simulated integrations

**Status:** Principle accepted. Provider choices open.

## Context
In the reference these are simulated: GSTN / GSTR-2B feed, GSTIN / PAN / bank verification,
AI tender and BOQ extraction, AI comparison analysis, vendor responses, market rates,
three-way match, and (unknown) bank-statement matching and email.

## Decision
- Every external dependency sits behind a port with interchangeable adapters. Each port has
  a `simulated` adapter for development and demos.
- Every stored result records its **provenance**: adapter name, provider, time, request
  reference. The UI shows a visible "Simulated" marker wherever provenance is simulated,
  as the reference already does for market rates.
- Simulated adapters cannot be enabled in an installation marked production unless the
  operator sets an explicit per-integration override, which is audited and shown in the UI.
- A simulated verification never sets a status to "verified". It sets "not verified
  (simulation)".
- Vendor-response simulation is a seed/demo tool only and is not shipped in production
  builds.
- Three-way match and landed-cost comparison are deterministic code, not integrations.

## Open — one decision per integration
| Integration | Needed for | Options to decide |
|---|---|---|
| Email | Registration, invitations, notifications | Provider; needed in Phase 1 |
| SMS / OTP | Mobile sign-up, if wanted | Provider, or drop mobile OTP |
| GSTIN and PAN verification | Registration, vendor approval | GSP / API provider, or manual review only |
| GSTR-2B | GST Verification | Upload of the JSON/Excel from the portal only, or a GSP feed |
| Bank account verification | Vendor approval | Provider, or cancelled-cheque review only |
| Market rates | Market Rate Intelligence | Data source — none identified |
| LLM | All AI capabilities | Provider, data-residency constraints, budget |
| File storage | Documents | S3-compatible in all three deployment models |
