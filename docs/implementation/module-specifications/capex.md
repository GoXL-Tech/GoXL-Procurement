# Module specification — `capex` (Project & CAPEX Setup)

Owner: **Ayush** · Kind: optional (`capex.setup`) · Depends on: `projects`, `documents`,
`organisations`, `ai_gateway` (all platform) · Consumers: Projects & Budget, Department
Views · Source: founder journey PDF p.14–17, screenshots 07a–07d, and screen 5 (Tender &
Project Plan) from 8 Dec 2026.

## What it is

The four-step wizard that brings a project into existence with its money already attached.
It ends in **one act**: the project, its departments, its CAPEX plan and every department's
allocation are created in a single transaction. A project that exists with no budget, or a
budget with no departments, is not a state anyone should have to clean up.

What this module owns is the *setting up*. The project itself belongs to `projects` and is
created through its public interface, never by writing its tables.

## Built

| Step | What it does |
|---|---|
| 1 — the project | A draft: business model, code, name, client, contract value, duration, start date, state, location, target saving. Everything is optional while it is a draft, because a draft is unfinished by definition. |
| 2 — the BOQ | Import a CSV or the first sheet of an .xlsx with the documented columns — **Description, UoM, Quantity, Rate**, optionally Category, Item Code, Department and Type — or paste the same as text. **All or nothing**: one bad row refuses the whole import, naming the row and what is wrong. A rate is typed in rupees, as the screen shows it, and stored in paise. |
| 3 — review and CAPEX | Add or remove lines by hand, with the **quantity formulator**: driver quantity × factor, plus waste. The formula is stored as it was typed, so the number can be explained later. Totals: tender value, CAPEX budget after the target saving, planned saving. |
| 4 — departments and create | Tick the departments, name each head, set each CAPEX share (must total 100%), then create. The project, its departments, the plan and the allocations land together, and the project goes live. |
| Documents | The tender copy, the BOQ file and anything else are kept with the draft through `documents`. |
| Afterwards | `GET /capex/projects/{id}/plan` gives the plan and every allocation in paise — the figures Projects & Budget and Department Views were missing. |

## Money (BRG-Q2)

Every amount is rounded to the **nearest paisa, half up**, the common Indian accounting
practice. On allocations the remainder goes to the **largest share**, so a project's
allocations add up to its CAPEX budget exactly and to 100%.

The rule lives in one file, `money.py`. **This was decided on 4 December 2026 on the
founder's behalf and is still to be confirmed;** if the answer is different, that file is
the only thing that changes.

## Endpoints (`/api/v1/capex`)

```
GET    /drafts                          open drafts                 capex.view
POST   /drafts                          start one (step 1)          capex.manage
GET    /drafts/{id}                     draft + lines + totals      capex.view
PATCH  /drafts/{id}                     edit step 1                 capex.manage
GET    /boq-template                    the columns a BOQ needs     capex.view
POST   /drafts/{id}/boq                 import a sheet (step 2)     capex.manage
POST   /drafts/{id}/boq/paste           paste BOQ lines             capex.manage
POST   /drafts/{id}/lines               add a line (step 3)         capex.manage
DELETE /drafts/{id}/lines/{line}        remove a line               capex.manage
GET    /drafts/{id}/totals              tender, budget, saving      capex.view
PUT    /drafts/{id}/departments         step 4's shares             capex.manage
POST   /drafts/{id}/create              create everything           capex.manage
GET    /projects/{id}/plan              the plan afterwards         capex.view
GET/POST /drafts/{id}/documents         tender copy, BOQ file       capex.view / manage
```

## Tender & Project Plan (screen 5, Y7, 8 Dec 2026)

A second screen in the same module, and a different audience: eight roles see it, while the
wizard above stays with the Super Admin. It is here rather than in a module of its own
because the tender file's purpose, the file itself and the AI capability that reads it are
already capex's — `tender.extract_conditions.v1` is gated on `capex.setup`, and
`documents.public.read_bytes` serves only the owning module, so the gateway already reads
those files *as capex*. A separate module would have split the register or forced the Y5
capability's gate to change.

| Table | What it holds |
|---|---|
| `capex_tender_documents` | which stored files are a project's tender pack, and who has read each one. The file stays in `documents`; this adds only what that module does not keep. |
| `capex_tender_conditions` | one row per condition: the tender's own wording, where it came from (`ai` / `manual`), and what a person did with it (`risk`, `note`, `decision`). |

```
GET    /projects/{id}/tender                      counts, labels, what is absent  capex.tender.view
GET    /projects/{id}/tender/documents            the pack                        capex.tender.view
POST   /projects/{id}/tender/documents            store a file and register it    capex.tender.contribute
POST   /projects/{id}/tender/documents/{d}/reviewed  "I have read this"           capex.tender.contribute
PATCH  /projects/{id}/tender/documents/{d}        what kind of document it is     capex.tender.contribute
GET    /projects/{id}/tender/conditions           the review table                capex.tender.view
POST   /projects/{id}/tender/conditions           type a condition in             capex.tender.review
PATCH  /projects/{id}/tender/conditions/{c}       rate, note, correct, decide     capex.tender.review
PUT    /projects/{id}/tender/conditions/{c}/note  the team's own note             capex.tender.contribute
DELETE /projects/{id}/tender/conditions/{c}       remove one typed by mistake     capex.tender.review
POST   /projects/{id}/tender/extract              ask the gateway to read it      capex.tender.review
```

**The line between a suggestion and a decision is the whole screen.** `extract` submits and
runs `tender.extract_conditions.v1` over the registered tender files and records whatever
comes back as **pending** conditions. Nothing accepts one but a person. Correcting an AI
wording keeps the model's own words in `ai_text`, so the gateway's record of what was
suggested and this module's record of what was decided can still be compared — and an AI
suggestion is **rejected, never deleted**, so the history keeps that a model said it and a
person threw it out. A condition typed by hand is recorded as accepted by the person who
typed it: they are the reviewer.

With the wording the model may suggest a `risk`, a `comment` (what it means for buying) and an
`action` (what to do). They are part of the suggestion: the risk is counted only once a person
has accepted or corrected the condition, and it stays empty where neither gave one. `simulated`
marks a suggestion that no AI made (the demonstration's), and every screen says so.

The kind of a document is read from its file name when nobody gives it, and a person can change
it. Conditions are read from `commercial`, `tender`, `addendum`, `notice` and `approval` files
(pdf or docx), ten at most in one reading. Drawings may be a zip, kept as it is.

With no provider configured — the state today, decision **D24** — `extract` produces
nothing, says so in words a screen can show, and the conditions are typed in. That is the
required behaviour, not a failure (AI hard rule 3). A second reading is refused while
suggestions from the first are still waiting for a decision, so nothing silently replaces
a suggestion nobody has looked at.

Who may do what (O-10, 11 Dec 2026, and GoXL, 2 Jan 2027): only the **Super Admin** decides a
clause (`capex.tender.review`). The Project Manager, the Procurement Manager and the Engineering
Head add files, mark them reviewed and write the team's note (`capex.tender.contribute`,
acc_0030). The other roles on the screen only look.

The screen's bar charts are read from the Project Schedule, the Procurement Planner and the
CAPEX control endpoints; this module computes no dates. In the chart by department a BOQ line
counts at its item's CAPEX rate, else at the tender rate less the target saving, and what
belongs to no department is stated beside the chart.

## Public interface

```
CAPABILITY                       the licence this module needs
plan(db, project_id)             the plan and every allocation, in paise
plan_or_none(db, project_id)     the same, or None
plans(db)                        every project's plan in this company
tender_risk_counts(db)           Y12: per project, how many tender conditions a person
                                 rated high / medium / low, how many nobody rated, and
                                 how many AI suggestions still await a decision
```

`tender_risk_counts` is a count of **human judgements**, not a score: a risk that a model
suggested counts only once a person has accepted it. A project with no conditions has no row at all,
rather than a row of zeros that would read as "nothing here is risky".

## Committed against the plan (26 Dec 2026)

Since 30 Dec 2026 committed is **purchase orders and released service orders together**
(`app.main.committed_reader`), with GST: an award for work makes no purchase order, so
nothing is counted twice.

`GET /capex/plans` and `GET /capex/projects/{id}/plan` now carry, beside the approved
CAPEX, what has been **committed** against it: `committed_paise`, `orders`,
`remaining_paise` and `capex_used_bp`. That is what Projects & Budget and Department
Views were missing.

The figure is Purchase Orders', read through a port the composition root wires
(`wire_capex`), so `capex` still depends on nothing and a company without Purchase
Orders is not forced to license it. For such a company every figure is `null` and
`committed_known` is false - *nobody records commitments here* is not *nothing has been
bought*. A project that simply has no orders yet gets a real zero.

There is no committed figure **per department**: a purchase order carries its project,
not a department, and no module publishes the department behind an order.

`plan(db, project_id)` and `plans(db)` called without an actor leave all of it out, which
is what the Dashboard and Analytics & Reports want - each reads commitment from its own
source, and the same figure twice would be the figure to doubt.

## Not built yet

1. ~~**Reading the tender.**~~ **Built 8 Dec 2026** (screen 5, above): the pack is
   registered, `extract` asks the gateway, and whatever it says arrives as a pending
   suggestion for a person to decide. No provider produces values yet (**D24**), so the
   conditions are typed in and the screen says so.
2. **The setup workbook** of step 1 — one file carrying Project, BOQ and Departments
   sheets. Only the BOQ sheet's columns are documented; the other two are an open gap
   (**BRG-P4**), and guessing a company's column names would be worse than asking.
3. **Demo projects** ("try a ready-made one"). Which organisations may have them, and how
   they are kept away from real workspaces, is **BRG-P5**. Nothing is offered until that
   is decided.
4. ~~**Writing the BOQ into the Masters.**~~ **Built 30 Dec 2026**: creating the project
   publishes `capex.boq_confirmed.v1` with every line, and Material Master and Service Master
   fill the project's lines from it or ask a person (see materials.md).
5. **The procurement calendar.** Listed under "Builds" on the screen; no dates are
   modelled yet.
6. **Changing a plan after it is created.** A plan is made once. Revising a budget is a
   real need and a real decision — who may, what happens to allocations already committed
   against — and nobody has taken it.

## Questions

| # | Question | Now |
|---|---|---|
| C-1 | Who may revise a CAPEX budget after the project is live, and what happens to commitments already made against an allocation? | A plan is created once and not changed. |
| C-2 | Should the BOQ become Material Master items automatically, or should somebody review them first? | Both, since 30 Dec 2026: a line with a known code fills itself; any other waits for a person. |
| C-3 | Is the target saving a percentage of the tender value, or a figure a person types? | A percentage, as the screen shows. |
| C-4 | Who may settle a tender condition (**O-10**)? | **Answered 11 Dec 2026: the Super Admin alone**, replacing the 8 Dec instruction (see `docs/founder-requirements/founder-answers-11dec2026.md`). `acc_0014` still grants `capex.tender.review` to eight designations; taking it back is a new access migration, not a code change here. |
| C-5 | Who rates a clause's risk (**BRG-T5**)? | **Answered 11 Dec 2026: AI rates it** from the tender document, as a labelled suggestion a person can change. Nothing is built: `risk` is still empty until a person sets it, and it needs the Claude key (**D24**). The screen and the CEO Summary count ratings as human judgements today, so both must start saying which came from the model. |

## Added for the approved design v2.5 (2 Jan 2027)

- **From tender to what is left** (`GET /control`, `GET /projects/{id}/control`): tender value,
  budget, asked for, at RFQ, ordered, received, left. An unknown figure is null, never zero.
  Each material carries one warning at most: over budget, over quantity, rate above tender or
  budget, or more asked for than is left. Values are without GST.
- **Setup reads more from the BOQ**: material or service, category, department and the departments'
  shares are guessed from the description (`app/core/phasing.py`) and can all be changed. A line
  can be edited (`PUT /drafts/{id}/lines/{line_id}`).
- **Calendar and budget by month**: needed-on-site is the project's start plus a usual share of
  its length for that category, and the RFQ date is that less a usual lead time. These are the
  approved design's planning assumptions, not rules the founder has set.
- **Team and sites** can be given in the same step; the team needs `projects.team.manage`.
- `GET /projects/{id}/tender/documents/{document_id}/link` opens a tender file.
