# ADR-0015: Workstream ownership and module split

**Status:** Decision 1 superseded by **ADR-0017** (three-person split by screen,
26 Nov 2026). Decisions 2–5 still stand. Originally proposed for founder review
(22 Nov 2026), from founder decisions of the same day.

## Decision
1. Two workstreams. **Ayush (A):** projects, capex, materials, services, requisitions,
   rfq, quotations, negotiation, purchase_orders; plus shared platform modules
   `documents` and `ai_gateway`; plus coordination of shared architecture and the
   foundation (5b, #6). **Aarya (B):** vendors, vendor_portal, delivery/GRN,
   invoices/GST, payables/ledger. Register: `docs/implementation/ownership-register.md`.
2. `materials` (Material Master) and `services` (Service Master) are separate optional
   modules (supersedes the single `materials` module in ADR-0010's grouping).
3. `projects` is a platform module (was `core.projects`); `documents` and `ai_gateway` are
   platform modules with public contracts both workstreams consume.
4. Cross-workstream integration only through the contracts in
   `docs/implementation/API-contracts/workstream-contracts.md` (X1–X8).
5. Business rules not given by the founder are recorded in
   `docs/founder-requirements/business-rule-gap-register.md` and not implemented.

## Consequences
- 39 modules instead of 38 (materials split in two). Capability catalogue unchanged in
  substance.
- `capex` hard-depends on materials and services; each can be licensed alone.
- An outbox relay becomes a foundation prerequisite for event-driven integrations.
- Modules without an owner were assigned on 25 Nov 2026: everything not Ayush's is Aarya's (BRG-O1, ownership register).
