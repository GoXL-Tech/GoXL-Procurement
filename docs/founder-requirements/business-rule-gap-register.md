# Business-rule gap register (Workstream A and shared)

Status: open (22 Nov 2026). Founder instruction: do not invent procurement-calendar lead
times, quantity formulas, rounding rules, mandatory fields or default department
structures; document classification and item-code generation before implementation.
**Nothing below is implemented until answered.** Where a module must behave somehow in the
meantime, the column "Behaviour until decided" says what it does — always the most
conservative choice (refuse, leave empty, or require the user to supply the value).

Related registers: `permission-gap-register.md` (permissions), `docs/discovery/open-decisions.md` (D-numbers).

## Ownership and shared design

| ID | Question | Behaviour until decided |
|---|---|---|
| BRG-O1 | Who owns Inventory & Assets, Bulk Orders & Call-offs, Service Orders & RA bills, Site Purchases, Market Rate Intelligence, AI Procurement Planner, Tender & Project Plan, Analytics/dashboards, Notifications, AI Assistant? | **Re-decided 26 Nov 2026 (ADR-0017, three-person screen split):** Aarya takes inventory, bulk orders, service orders, analytics & reports and past data & forecast; Savitri takes the Notification Center; Ayush takes the Tender & Project Plan, Dashboard and CEO Summary; Market Rate Intelligence, the AI Procurement Planner and the AI Assistant go to the later pool. **Site Purchases is not among the 35 screens and still has no owner — open question O-1.** See the ownership register. |
| BRG-O2 | Shared category taxonomy for materials, services and vendor categories (needed for RFQ vendor matching): owned by materials/services and read by vendors, or a separate platform reference module? | Specs assume materials/services publish category codes; confirm with Aarya |
| BRG-O3 | Development Division Plan: share with engineering so the ownership register can be reconciled | Register reflects conversation decisions only |

## Project setup (capex, projects)

| ID | Question | Source | Behaviour until decided |
|---|---|---|---|
| BRG-P1 | Mandatory project fields: name only, or also client, contract value, duration, start date? | Screen 7 shows the fields without required markers | Only fields the user enters are stored; creation requires name (the only field without which a project cannot be identified) — **confirm** |
| BRG-P2 | Malware scanning for uploads: which scanner, and may production run without one? | — | Status `not_scanned`, shown in UI; production guard to be decided |
| BRG-P3 | Retention period for uploaded tender/BOQ documents and their deletion | — | Kept; soft delete only |
| BRG-P4 | Setup workbook format: column names for the Project and Departments sheets | Screen 7 | **Answered 11 Dec 2026 (founder): not needed as a workbook** - the project and its departments are entered in the **setup section** (the wizard), which is what is built. The BOQ sheet import stays as it is. see `founder-requirements/founder-answers-11dec2026.md` |
| BRG-P5 | Demo projects: available in which organisations, and how are they kept separate? | Screen 7 "Try a ready-made demo" | **Answered in part 11 Dec 2026 (founder): yes** - demo data will be added, with a user guide, a setup journey and an FAQ in the platform. **Still needed:** how demo data is kept out of a real workspace (standing proposal: only organisations a Platform Administrator flags `demo`; demo data never loadable into a live workspace). Content is BRG-P6 / BRG-P7. see `founder-requirements/founder-answers-11dec2026.md`. Until the isolation rule is confirmed: demo endpoints refuse in every organisation until the flag exists |
| BRG-P6 | Demo project content for each business model (EPC, Civil, Manufacturer, General Contractor) | Screenshots show manufacturer, EPC, generic only | No demo content shipped until supplied |
| BRG-P7 | Default departments per business model | Screenshot 07d shows an EPC demo (Civil, Mechanical, Piping, Electrical, EC/IT, Maintenance, Admin) — treated as sample data, not a default | User adds departments; no defaults |
| BRG-P8 | Department head: free-text name (screenshot), a user, or both? | Screenshot 07d | Store optional user link and optional name; neither required — **confirm** |
| BRG-P9 | Are PM and Engineer-in-charge assignments mandatory at creation? How many of each? | Screen 7 step 4 | Optional, any number |
| BRG-P10 | Project code format and uniqueness | — | Code supplied by user, unique per organisation |
| BRG-P11 | Project lifecycle (statuses, closing, editing after creation, CAPEX revisions / versioning) | — | Status `active` only; CAPEX plan editable only before creation |
| BRG-P12 | Sites and stores (Project Teams screen): part of project setup now or later? | Screen 8 | Not in the first project PRs |
| BRG-P13 | Business model per project vs per organisation (screen 7 asks again at project setup) | Screen 7 | Defaults to the organisation's model; per-project override stored but only affects labels — **confirm** (D21) |

## BOQ, quantities and money

| ID | Question | Source | Behaviour until decided |
|---|---|---|---|
| BRG-Q1 | Quantity formulator: formula combining driver quantity, × factor and + waste % | Screenshot 07c columns | Columns stored as entered; quantity is what the user enters; no formula applied |
| BRG-Q2 | Rounding of tender value, CAPEX budget, planned saving and allocations | — | **Put to the founder 11 Dec 2026; the answer - "managed by the account manager or the highest authority of the company, separately" - names who owns the figure, not how the system rounds, so the arithmetic is still unconfirmed** (see `founder-requirements/founder-answers-11dec2026.md`). **Decided 4 Dec 2026 (Ayush, on the founder's behalf — to be confirmed):** every money amount is rounded to the **nearest paisa, half up**, the common Indian accounting practice. On department allocations the remainder goes to the **largest share**, so the allocations always add up to the CAPEX budget exactly and to 100%. The rule lives in one place (`app/modules/capex/money.py`); if the founder wants something else it is one change. |
| BRG-Q3 | Target saving %: allowed range, default, per project or per organisation | Screenshot 07c shows 5% | Required input, 0–100%, no default |
| BRG-Q4 | Unit of measure list (free text or controlled) | Screenshots show MT, Bag, m, Nos, inch-dia | Free text, trimmed |
| BRG-Q5 | Category auto-detection ("categories are auto-detected") — method | Screen 7 step 2 | Category left empty unless supplied in the file |
| BRG-Q6 | Duplicate BOQ lines (same description/code twice): merge, warn or allow? | — | Allowed, flagged |

## Material / Service Master

| ID | Question | Behaviour until decided |
|---|---|---|
| BRG-M1 | Item-code generation scheme (reference shows `STL-001`, `CEM-001`, `SM-EPC-001`): prefix source, sequence scope (organisation / project / category), editability | Code must be supplied; generation refused |
| BRG-M2 | Matching a BOQ line to an existing catalogue item (by code, by exact description, manual) | Only exact item-code match links; otherwise a new item is proposed for confirmation, never auto-created silently |
| BRG-M3 | Material vs service classification when the file does not say (keywords? unit? category? manual) | User must classify each unclassified line before step 3 completes |
| BRG-M4 | HSN / SAC validation (format only, or against the official list) | Format check only (digits, length) — confirm lengths |
| BRG-M5 | Approved brands: free list or linked to vendors / manufacturers | Free list |
| BRG-M6 | Remaining budget and approved scope value formulas (which rate — CAPEX or tender?) | Not displayed until defined |
| BRG-M7 | Historical purchase prices before the suite (legacy import format) | Only prices from POs issued in the suite |
| BRG-M8 | Benchmark rate source (manual, Market Rate Intelligence) | Manual entry, labelled "manual" |

## Procurement calendar

| ID | Question | Behaviour until decided |
|---|---|---|
| BRG-C1 | Source of lead times | **Answered 11 Dec 2026 (founder): the vendor fills it in**, and later the system predicts a lead time from accumulated history. A vendor already quotes `delivery_days`, which exists only once an RFQ does - after the planner's moment - so from 29 Dec a lead time is typed into the plan and each row records whether a person or a vendor gave it (`lead_time_source`). The prediction is not built. see `founder-requirements/founder-answers-11dec2026.md`. Until then: calendar row created only when the user enters a lead time |
| BRG-C2 | Source of the need-by date (BOQ, schedule, user) | **Still unanswered.** From 29 Dec the procurement plan takes it as typed in, per material per project, and records who typed it (see `docs/implementation/module-specifications/planner.md`) |
| BRG-C3 | Release-RFQ-by formula (screens show need date − lead time; buffers?) | **Answered 11 Dec 2026 (founder): the company's own Super Admin sets it** - a setting of the institution, not a figure fixed by the product. **Built 29 Dec 2026**: `organisation_settings.rfq_buffer_days`, set by the Super Admin on Organisation Setup; null means the planner shows the plain subtraction and says so. see `founder-requirements/founder-answers-11dec2026.md`. Until then: shown only when both inputs exist, computed as need-by − lead time, labelled as a plain subtraction. Nothing stores either input today, so the Tender & Project Plan screen's procurement chart (8 Dec) is served as absent rather than drawn. |
| BRG-C4 | Calendar for services vs materials | Same rules for both until told otherwise |

## Tender extraction

| ID | Question | Behaviour until decided |
|---|---|---|
| BRG-T1 | Fields beyond completion period, LD, defect liability, EMD (price variation is shown elsewhere) | Only the four named fields |
| BRG-T2 | Units/format of each field (LD as % per week with cap? defect liability in months?) | Stored as text plus optional structured value the reviewer confirms |
| BRG-T3 | AI provider (D24) and data-residency limits | **Provider answered 11 Dec 2026: Claude (Anthropic API).** The **residency half is not answered** - whether a tender document may leave India. see `founder-requirements/founder-answers-11dec2026.md`. Until then: simulated provider only, labelled, refused in production |
| BRG-T4 | Who may settle a tender condition — accept, correct or reject it (**O-10**) | **Answered 11 Dec 2026 (founder): the Super Admin**, which **replaces** the 8 Dec instruction that gave it to the eight roles that can open the screen. `acc_0014` still grants those eight; a new access migration must remove them. see `founder-requirements/founder-answers-11dec2026.md` |
| BRG-T5 | Is a clause's risk rating a person's judgement, or should something compute it? | **Answered 11 Dec 2026 (founder): AI** - it reads the tender document and rates the clause. Under the AI rules that is a **suggestion**: labelled as the model's, changeable by a person, and empty (never "low") when no provider answers. Needs the Claude key (D24); the screen and the CEO Summary must also say which ratings came from the model. see `founder-requirements/founder-answers-11dec2026.md`. Until then: a person's - `risk` is empty until somebody sets it. |
