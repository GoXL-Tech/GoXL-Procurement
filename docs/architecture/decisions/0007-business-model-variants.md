# ADR-0007: Business-model variants

**Status:** Accepted in principle (founder brief v2.0 §3, §9). Per-model contents partly
unknown.

## Decision
Four models — EPC contractor; Civil & infrastructure contractor; Manufacturing / plant
capex; Other contractor / service company ("general contractor"). Each is a **profile**:
terminology map, default visible modules, default departments and categories, timing
defaults, role substitutions, demo project. Known contents are in
`docs/founder-requirements/business-model-variations.md`.

What a user can do = **entitlement** (licensed) ∩ **organisation configuration**
(business-model profile + size preset + Super Admin choices; can hide, never grant) ∩
**role permission and scope**. Enforced server-side in one place; the frontend renders the
result from `/me/capabilities`. No module contains business-model conditionals.

Known defaults:
- General contractor: Market Rate Intelligence and Negotiation & Auction off.
- Manufacturer: "Capex Approval and Plan" label; Engineering Head substitutes for Project
  Manager in the Simple requisition chain.
- EPC: all modules on; "Tender & Project Plan" label.

## Open
D21: Civil differences; full manufacturer rename list; per-model departments and
categories; whether the model can differ per project.
