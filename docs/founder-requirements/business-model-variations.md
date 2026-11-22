# Business-model variations

The business model is chosen per organisation (journey stage 2) and per project setup
(screen 7: "defaults for departments, categories and procurement timing adapt to the
model"). It is configuration, not code (ADR-0007).

## What the sources state

| Model (screen 7 label) | Described as | Known differences | Source |
|---|---|---|---|
| EPC contractor | Turnkey engineering, procurement and construction — plant, utilities, pipelines | Features on: tender BOQ and conditions review (LD, price variation); long-lead planner with delay / LD exposure; negotiation and reverse auction; market benchmarks (steel, cement, copper…); vendor portal and three-way match. Modules renamed: Tender & Project Plan, Project & CAPEX Setup. All modules on. | 01, 07a |
| Civil & infrastructure contractor | Roads, buildings, bridges, water and township works | **None stated** | 07a |
| Manufacturing / plant capex | Capex for new lines, expansions and plant utilities | Screens renamed — "Capex Approval and Plan" for Tender & Project Plan. Engineering Head replaces Project Manager in the Simple requisition chain and as technical approver. | JM p.1, p.2, p.4, p.5 |
| Other contractor / service company (= "general contractor") | Any project-based company — MEP, fit-outs, installation, services | **Market Rate Intelligence and Negotiation & Auction switched off.** | JM p.4 |

The sign-in demo picker offers three types (manufacturer, EPC contractor, general
contractor); project setup offers four models. Civil appears only in project setup.

## What a model profile controls

Terminology map · default visible modules · default departments · default material and
service categories · procurement timing defaults (lead times) · default role substitutions
(e.g. Engineering Head for Project Manager) · sample/demo project.

A profile can only hide or rename; it never grants a capability the customer is not
entitled to (ADR-0007).

## Gaps (M9)

1. Civil model: any differences at all.
2. Manufacturer: full rename list beyond "Capex Approval and Plan"; whether negotiation and
   market intelligence are on.
3. Default departments and categories per model (EPC defaults visible in 07d: Civil,
   Mechanical, Piping, Electrical, EC/IT, Maintenance, Admin; demo also shows Stores).
4. Whether the model is fixed per organisation, or can vary per project (screen 7 asks for
   it again at project setup). Proposed: organisation default, overridable per project for
   terminology and timing only; module visibility follows the organisation.
