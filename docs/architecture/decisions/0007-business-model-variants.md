# ADR-0007: Business-model variants

**Status:** Proposed.

## Context
At registration a buyer picks EPC contractor, civil and infrastructure contractor,
manufacturing / plant capex, or other contractor / service company. The reference then
renames screens (a manufacturer sees "Capex Approval and Plan" for "Tender & Project Plan"),
changes default departments and categories, and switches modules off (general contractor
loses Market Rate Intelligence and Negotiation & Auction).

## Proposal
A business model is a **data profile**, not a code path.

A profile contains only: a terminology map (label overrides), default module visibility,
default departments and categories, default role names, and default rule values. No module
contains `if business_model == ...`.

What a user sees is the intersection of three independent layers:

1. **Entitlement** — what the customer bought (commercial, set by the provider).
2. **Business-model profile and organisation settings** — what the organisation chose to
   show (set by its administrator; can only hide, never grant).
3. **Role permission and scope** — what this user may do.

The backend enforces all three; the frontend only mirrors the result.

## Consequences
- A new business model is a new profile file plus tests, not a release.
- Size presets (ADR-0006) are a fourth default source, applied once at onboarding and
  editable afterwards; they are not a live layer.
- Package tests run against profiles in pairs rather than every combination.

## Needs confirmation
The exact per-model differences. Only the EPC description and the general-contractor
switch-offs are visible in the references.
